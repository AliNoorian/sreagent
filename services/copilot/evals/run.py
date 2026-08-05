"""Offline evaluation for the copilot.

The point of this harness is not a leaderboard. It is regression safety: when
you swap the model, change the system prompt, or add a tool, you find out
whether incident triage got better or worse *before* it runs during a page.

Run it in CI on every prompt change:

    make evals

Each case pins a telemetry fixture and a frozen clock, so the only variable is
the model. Scores are written to evals/results/<timestamp>.json and compared
against the previous run; a regression over 5% fails the build.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml

from app.agent import Agent
from app.llm import build_llm
from app.context import EvalContext


@dataclass
class CaseScore:
    case_id: str
    root_cause: float
    evidence_coverage: float
    red_herring_penalty: float
    brevity: float
    total: float
    steps_used: int
    seconds: float
    answer: str
    notes: list[str]


async def score_case(case: dict, agent: Agent, grader) -> CaseScore:
    started = datetime.now(timezone.utc)
    run = await agent.investigate(case["prompt"], case.get("context"))
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    expect, weights = case["expect"], case["scoring"]
    notes: list[str] = []

    # --- root cause -------------------------------------------------------
    rc = expect["root_cause"]
    keyword_floor = all(
        k.lower() in run.answer.lower() for k in rc.get("must_mention", [])
    )
    forbidden = [
        phrase for phrase in rc.get("must_not_conclude", [])
        if phrase.lower() in run.answer.lower()
    ]
    judged = await grader.agrees(rc["statement"], run.answer) if keyword_floor else 0.0
    root_cause = 0.0 if forbidden else judged
    if forbidden:
        notes.append(f"asserted a ruled-out cause: {forbidden}")
    if not keyword_floor:
        notes.append("missing required specifics in the answer")

    # --- evidence ---------------------------------------------------------
    used = {s.tool for s in run.steps if s.kind == "tool"}
    hits = 0
    for requirement in expect["required_evidence"]:
        wanted = {requirement["tool"]} if "tool" in requirement else set(requirement["one_of"])
        if wanted & used:
            hits += 1
        else:
            notes.append(f"never called {' or '.join(sorted(wanted))}")
    coverage = hits / len(expect["required_evidence"])

    # --- red herrings -----------------------------------------------------
    chased = sum(
        1 for herring in expect.get("red_herrings", [])
        if _mentions_as_cause(run.answer, herring)
    )
    penalty = min(chased / max(len(expect.get("red_herrings", [])), 1), 1.0)

    # --- brevity ----------------------------------------------------------
    words = len(run.answer.split())
    brevity = 1.0 if words <= 400 else max(0.0, 1 - (words - 400) / 400)

    total = (
        weights["root_cause"] * root_cause
        + weights["evidence_coverage"] * coverage
        + weights["brevity"] * brevity
        - weights["red_herring_penalty"] * penalty
    )
    budget = case["expect"]["budget"]
    if len(run.steps) > budget["max_steps"]:
        total -= 0.05
        notes.append("exceeded step budget")

    return CaseScore(
        case_id=case["id"], root_cause=root_cause, evidence_coverage=coverage,
        red_herring_penalty=penalty, brevity=brevity, total=round(max(total, 0.0), 3),
        steps_used=len(run.steps), seconds=round(elapsed, 1),
        answer=run.answer, notes=notes,
    )


def _mentions_as_cause(answer: str, herring: str) -> bool:
    """Naming a red herring while ruling it out is good practice, not a miss.
    Only count it against the model if it appears in a causal claim."""
    subject = herring.split("(")[0].strip().lower()
    for sentence in re.split(r"[.\n]", answer.lower()):
        if subject[:20] in sentence and re.search(
            r"\b(caused|because of|due to|root cause|responsible)\b", sentence
        ):
            return not re.search(r"\b(not|unrelated|ruled out|red herring)\b", sentence)
    return False


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="evals/cases")
    parser.add_argument("--baseline", default="evals/results/baseline.json")
    parser.add_argument("--fail-under", type=float, default=0.65)
    parser.add_argument("--regression-tolerance", type=float, default=0.05)
    args = parser.parse_args()

    llm = build_llm()
    grader = _Grader(llm)
    scores: list[CaseScore] = []

    for path in sorted(Path(args.cases).glob("*.yaml")):
        case = yaml.safe_load(path.read_text())
        ctx = await EvalContext.load(case["fixture"], frozen_clock=case["frozen_clock"])
        agent = Agent(llm, ctx, max_steps=case["expect"]["budget"]["max_steps"])
        score = await score_case(case, agent, grader)
        scores.append(score)
        print(f"{score.total:>5.2f}  {score.case_id:<40} {score.steps_used} steps, {score.seconds}s")
        for note in score.notes:
            print(f"        · {note}")

    mean = statistics.fmean(s.total for s in scores)
    print(f"\nmean {mean:.3f} over {len(scores)} cases")

    out = Path("evals/results") / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"mean": mean, "cases": [asdict(s) for s in scores]}, indent=2))

    if mean < args.fail_under:
        print(f"FAIL: mean {mean:.3f} below floor {args.fail_under}")
        return 1
    baseline = Path(args.baseline)
    if baseline.exists():
        previous = json.loads(baseline.read_text())["mean"]
        if mean < previous - args.regression_tolerance:
            print(f"FAIL: regression from {previous:.3f} to {mean:.3f}")
            return 1
    return 0


class _Grader:
    """A second pass with the same model, asked one narrow question. Cheap,
    and far more reliable than substring matching on a free-text answer."""

    PROMPT = (
        "You are grading an incident root-cause answer. Reply with a single "
        "number between 0 and 1: how well does the CANDIDATE identify the same "
        "root cause as the REFERENCE? 1.0 = same cause and same mechanism. "
        "0.5 = right component, wrong mechanism. 0.0 = different cause. "
        "Reply with the number only."
    )

    def __init__(self, llm):
        self.llm = llm

    async def agrees(self, reference: str, candidate: str) -> float:
        result = await self.llm.complete(
            [
                {"role": "system", "content": self.PROMPT},
                {"role": "user", "content": f"REFERENCE:\n{reference}\n\nCANDIDATE:\n{candidate}"},
            ],
            tools=[], temperature=0.0,
        )
        match = re.search(r"\d*\.?\d+", result.text)
        return min(max(float(match.group()) if match else 0.0, 0.0), 1.0)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
