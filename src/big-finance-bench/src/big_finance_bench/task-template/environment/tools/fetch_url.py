#!/opt/bfb-env/bin/python
"""CLI wrapper around upstream BigFinanceBench FetchUrlTool."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

_VENV_PYTHON = "/opt/bfb-env/bin/python"
if os.path.exists(_VENV_PYTHON):
    try:
        import big_finance_harness  # noqa: F401
    except ImportError:
        os.execv(_VENV_PYTHON, [_VENV_PYTHON, *sys.argv])

from big_finance_harness.tools.base import ToolError
from big_finance_harness.tools.fetch_url import FetchUrlTool


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch an HTML or PDF URL with optional BM25 paragraph retrieval."
    )
    parser.add_argument("--url", required=True, help="HTTP(S) URL to fetch")
    parser.add_argument("--query", default=None, help="Optional BM25 query for in-document retrieval")
    parser.add_argument("--max-tokens", type=int, default=6000, help="Token budget (500-20000)")
    args = parser.parse_args()

    try:
        tool = FetchUrlTool()
        payload = {"url": args.url, "max_tokens": args.max_tokens}
        if args.query:
            payload["query"] = args.query
        print(asyncio.run(tool.run(payload)))
        return 0
    except (ToolError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
