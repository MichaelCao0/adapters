#!/opt/bfb-env/bin/python
"""CLI wrapper around upstream BigFinanceBench EdgarSearchTool."""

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
from big_finance_harness.tools.edgar_search import EdgarSearchTool


def main() -> int:
    parser = argparse.ArgumentParser(description="Search SEC EDGAR filings by ticker.")
    parser.add_argument("--ticker", required=True, help="U.S. ticker symbol (e.g. AAPL)")
    parser.add_argument("--form-type", default=None, help="Optional form filter (e.g. 10-K)")
    parser.add_argument("--limit", type=int, default=20, help="Maximum filings to return (1-50)")
    args = parser.parse_args()

    try:
        tool = EdgarSearchTool()
        payload = {"ticker": args.ticker, "limit": args.limit}
        if args.form_type:
            payload["form_type"] = args.form_type
        print(asyncio.run(tool.run(payload)))
        return 0
    except (ToolError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
