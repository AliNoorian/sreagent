"""Validate the configured LLM endpoint from inside the copilot container."""

from __future__ import annotations

import asyncio
import json

from .llm import ProviderError, build_llm
from .settings import ConfigurationError


async def _main() -> int:
    llm = None
    try:
        llm = build_llm()
        print(json.dumps({"configuration": llm.settings.redacted()}, indent=2))
        result = await llm.probe()
        print(json.dumps({"connection": result.as_dict()}, indent=2))
        if result.model_available is False:
            print("Configured model was not returned by GET /v1/models.")
            return 2
        return 0
    except (ConfigurationError, ProviderError, ValueError) as exc:
        print(f"LLM check failed: {exc}")
        return 1
    finally:
        if llm is not None:
            await llm.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
