"""Catalog-to-Prometheus rule reconciler.

The process has two modes:

* ``render`` writes one deterministic rule file and exits.
* ``--reconcile-prometheus`` keeps the generated file current, asks
  Prometheus to reload after a successful write, and exposes health/metrics.

It intentionally accepts only explicit Prometheus expressions from the
catalog. SQL/span predicates and Loki expressions belong to their respective
evaluators and are skipped rather than being emitted as invalid PromQL.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterable

import yaml

from promrules import SLO, render

log = logging.getLogger("sreagent.ruler")


@dataclass
class State:
    discovered: int = 0
    rendered: int = 0
    skipped: int = 0
    errors: int = 0
    last_success: float = 0.0
    last_error: str = ""


STATE = State()


def _window_days(raw: object) -> int:
    value = str(raw or "30d").strip().lower()
    if not value.endswith("d") or not value[:-1].isdigit():
        raise ValueError(f"SLO window must be an integer number of days, got {value!r}.")
    days = int(value[:-1])
    if days < 1 or days > 400:
        raise ValueError("SLO window must be between 1d and 400d.")
    return days


def load_catalog(root: str | Path) -> list[SLO]:
    slos: list[SLO] = []
    STATE.discovered = STATE.skipped = 0
    for path in sorted(Path(root).glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        metadata = document.get("metadata") or {}
        spec = document.get("spec") or {}
        service = str(metadata.get("name") or "").strip()
        owner = str(metadata.get("owner") or "unowned").strip()
        tier = int(metadata.get("tier", 3))
        runbook = str(spec.get("runbook") or "").strip()
        if not service:
            raise ValueError(f"{path}: metadata.name is required.")

        for raw in spec.get("slos") or []:
            STATE.discovered += 1
            indicator = raw.get("indicator") or {}
            source = str(indicator.get("source") or "").lower()
            if source != "prometheus":
                STATE.skipped += 1
                log.warning(
                    "Skipping %s/%s: source %r is not a rule expression.",
                    service,
                    raw.get("name"),
                    source,
                )
                continue
            good = indicator.get("good_expr") or indicator.get("good")
            total = indicator.get("total_expr") or indicator.get("total")
            if not good or not total:
                raise ValueError(
                    f"{path}: {service}/{raw.get('name')} needs good and total expressions."
                )
            objective = float(raw["objective"])
            if not 0 < objective < 100:
                raise ValueError(
                    f"{path}: {service}/{raw.get('name')} objective must be between 0 and 100."
                )
            name = str(raw.get("name") or "").strip()
            if not name or len(name) > 120:
                raise ValueError(f"{path}: every SLO needs a name of at most 120 characters.")
            if len(str(good)) > 50_000 or len(str(total)) > 50_000:
                raise ValueError(f"{path}: {service}/{name} expression exceeds 50,000 characters.")
            if tier < 0 or tier > 9:
                raise ValueError(f"{path}: metadata.tier must be between 0 and 9.")
            slos.append(
                SLO(
                    service=service,
                    name=name,
                    objective=objective,
                    window_days=_window_days(raw.get("window")),
                    good_expr=str(good),
                    total_expr=str(total),
                    tier=tier,
                    owner=owner,
                    runbook=runbook,
                    source="prometheus",
                )
            )
    STATE.rendered = len(slos)
    return slos


def render_catalog(catalog_dir: str | Path) -> str:
    return render(load_catalog(catalog_dir))


def write_atomic(path: str | Path, content: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=target.parent, prefix=".slo-", delete=False
    ) as handle:
        handle.write(content)
        handle.flush()
        temporary = Path(handle.name)
    temporary.chmod(0o644)
    temporary.replace(target)


def reload_prometheus(url: str) -> None:
    request = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(request, timeout=10) as response:
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"Prometheus reload returned HTTP {response.status}.")


def reconcile(catalog_dir: str, output: str, reload_url: str) -> None:
    try:
        content = render_catalog(catalog_dir)
        write_atomic(output, content)
        reload_prometheus(reload_url)
        STATE.last_success = time.time()
        STATE.last_error = ""
        log.info(
            "Rendered %d SLOs (%d skipped) and reloaded Prometheus.",
            STATE.rendered,
            STATE.skipped,
        )
    except Exception as exc:
        STATE.errors += 1
        STATE.last_error = str(exc)[:500]
        log.exception("Rule reconciliation failed")


def _metrics() -> bytes:
    lines = [
        "# HELP sreagent_ruler_catalog_slos SLO definitions discovered in the catalog.",
        "# TYPE sreagent_ruler_catalog_slos gauge",
        f"sreagent_ruler_catalog_slos {STATE.discovered}",
        "# HELP sreagent_ruler_rendered_slos SLO definitions rendered as rules.",
        "# TYPE sreagent_ruler_rendered_slos gauge",
        f"sreagent_ruler_rendered_slos {STATE.rendered}",
        "# HELP sreagent_ruler_skipped_slos Unsupported SLO definitions skipped.",
        "# TYPE sreagent_ruler_skipped_slos gauge",
        f"sreagent_ruler_skipped_slos {STATE.skipped}",
        "# HELP sreagent_ruler_reconcile_errors_total Failed reconciliation passes.",
        "# TYPE sreagent_ruler_reconcile_errors_total counter",
        f"sreagent_ruler_reconcile_errors_total {STATE.errors}",
        "# HELP sreagent_ruler_last_success_timestamp_seconds Last successful reconciliation.",
        "# TYPE sreagent_ruler_last_success_timestamp_seconds gauge",
        f"sreagent_ruler_last_success_timestamp_seconds {STATE.last_success:.3f}",
        "",
    ]
    return "\n".join(lines).encode()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/metrics":
            body, status, content_type = _metrics(), 200, "text/plain; version=0.0.4"
        elif self.path in {"/healthz", "/readyz"}:
            ready = STATE.last_success > 0
            body = (b'{"ok":true}' if ready else b'{"ok":false}')
            status, content_type = (200 if ready else 503), "application/json"
        else:
            body, status, content_type = b"not found\n", 404, "text/plain"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        log.debug(format, *args)


def serve(address: str) -> ThreadingHTTPServer:
    host, raw_port = address.rsplit(":", 1)
    server = ThreadingHTTPServer((host, int(raw_port)), Handler)
    threading.Thread(target=server.serve_forever, name="ruler-http", daemon=True).start()
    return server


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("command", nargs="?", choices=["render"])
    value.add_argument("--out", default=os.getenv("RULE_OUTPUT", "/rules/slo.yml"))
    value.add_argument(
        "--catalog", default=os.getenv("CATALOG_DIR", "/catalog/services")
    )
    value.add_argument("--reconcile-prometheus", action="store_true")
    value.add_argument("--interval", type=float, default=30)
    value.add_argument(
        "--reload-url",
        default=os.getenv("PROMETHEUS_RELOAD_URL", "http://prometheus:9090/-/reload"),
    )
    value.add_argument("--listen", default=os.getenv("RULER_LISTEN", "0.0.0.0:8080"))
    return value


def main(argv: Iterable[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    if args.command == "render":
        content = render_catalog(args.catalog)
        if args.out == "-":
            print(content, end="")
        else:
            write_atomic(args.out, content)
        return 0
    if not args.reconcile_prometheus:
        parser().error("choose 'render' or --reconcile-prometheus")

    stopped = threading.Event()

    def stop(_signum, _frame):
        stopped.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    server = serve(args.listen)
    try:
        while not stopped.is_set():
            reconcile(args.catalog, args.out, args.reload_url)
            stopped.wait(max(args.interval, 1))
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
