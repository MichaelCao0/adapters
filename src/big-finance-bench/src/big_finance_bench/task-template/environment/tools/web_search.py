#!/opt/bfb-env/bin/python
"""CLI wrapper around upstream BigFinanceBench WebSearchTool."""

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
from big_finance_harness.tools.web_search import WebSearchTool


def main() -> int:
    parser = argparse.ArgumentParser(description="Search the public web via SerpAPI or Tavily.")
    parser.add_argument("--query", required=True, help="Search query string")
    parser.add_argument("--max-results", type=int, default=5, help="Maximum results to return")
    args = parser.parse_args()

    try:
        tool = WebSearchTool(max_results=args.max_results)
        print(asyncio.run(tool.run({"query": args.query})))
        return 0
    except (ToolError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
