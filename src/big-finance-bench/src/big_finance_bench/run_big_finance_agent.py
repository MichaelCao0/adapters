#!/opt/bfb-env/bin/python
"""Container-side runner for BigFinanceAgent.

Executes the unmodified ``big_finance_harness.agent.run_question`` ReAct loop
and writes the exact outputs consumed by the Harbor verifier:
- ``/app/output/answer.txt``: final answer string
- ``/app/output/trace.json``: full serialized ``RunRecord``
- ``/logs/agent/big_finance_trace.json``: copy of ``RunRecord`` for Harbor stats
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
from pathlib import Path

from big_finance_harness.agent import run_question
from big_finance_harness.models import make_client
from big_finance_harness.prompts import SYSTEM_PROMPT
from big_finance_harness.tools import default_tools


async def _execute(args: argparse.Namespace) -> int:
    # Unset empty base URL overrides so SDKs fall back to provider defaults.
    for var in ("OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "GEMINI_API_BASE", "GOOGLE_GEMINI_BASE_URL"):
        if not os.environ.get(var):
            os.environ.pop(var, None)

    query = Path(args.query_file).read_text(encoding="utf-8").strip()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    client = make_client(args.model)
    tools = default_tools()

    record = await run_question(
        question_id=args.question_id,
        question=query,
        reference_answer=None,
        client=client,
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        temperature=args.temperature,
        thinking=args.thinking,
        max_steps=args.max_steps,
        max_output_tokens=args.max_output_tokens,
    )

    trace_json = record.model_dump_json(indent=2)
    trace_path = output_dir / "trace.json"
    trace_path.write_text(trace_json + "\n", encoding="utf-8")

    answer_text = (record.final_answer or "").strip()
    (output_dir / "answer.txt").write_text(answer_text + "\n", encoding="utf-8")

    if args.trace_log:
        log_path = Path(args.trace_log)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(trace_path, log_path)

    print(
        f"BigFinanceAgent finished: stop_reason={record.stop_reason}, "
        f"steps={len(record.steps)}, prompt_tokens={record.total_prompt_tokens}, "
        f"completion_tokens={record.total_completion_tokens}"
    )
    if record.error:
        print(f"Agent error: {record.error}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run BigFinanceBench ReAct agent.")
    parser.add_argument("--model", required=True, help="provider:snapshot model ID")
    parser.add_argument("--query-file", required=True, help="Path to raw query text")
    parser.add_argument("--output-dir", default="/app/output")
    parser.add_argument("--trace-log", default="/logs/agent/big_finance_trace.json")
    parser.add_argument("--question-id", default="harbor-task")
    parser.add_argument("--max-steps", type=int, default=50)
    parser.add_argument("--max-output-tokens", type=int, default=65536)
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument(
        "--thinking",
        choices=("off", "low", "medium", "high", "max"),
        default="off",
    )
    args = parser.parse_args()
    return asyncio.run(_execute(args))


if __name__ == "__main__":
    raise SystemExit(main())
