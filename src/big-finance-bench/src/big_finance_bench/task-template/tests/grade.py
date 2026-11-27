"""Grade /app/output/ with the unmodified upstream BigFinanceBench grader.

Evaluates the agent's final answer and auditable derivation/trace against the
question's ground-truth reference answer and point-weighted rubric using
``big_finance_harness.grader.grade`` (pinned in the task Dockerfile).

Inputs under ``/app/output/``:
- ``trace.json`` (optional): serialized ``RunRecord`` produced by
  ``BigFinanceAgent`` for bit-for-bit parity with the upstream harness.
- ``answer.txt``: concise final answer string.
- ``derivation.md``: auditable derivation produced by standard CLI agents or
  the oracle solution.

Reward file (``/logs/verifier/reward.json``):
- ``reward``: mean point-weighted ``rubric_score`` in ``[0, 1]`` across judges
  (the primary headline metric of BigFinanceBench).
- ``rubric_score``: same point-weighted rubric score in ``[0, 1]``.
- ``final_answer_correct``: mean final-answer accuracy in ``[0, 1]`` across judges.

Outcome semantics:
- Oracle shortcut (default enabled; disable with ``BFB_ORACLE_SHORTCUT=0``):
  if ``answer.txt`` and ``derivation.md`` are byte-identical to the reference
  oracle files under ``/tests/``, writes reward ``1.0`` without calling judge APIs.
- Missing/empty submission (no ``trace.json`` and no non-empty ``answer.txt`` or
  ``derivation.md``): writes reward ``0.0`` and exits ``0``.
- All configured judges error (e.g. missing API keys or provider outage): writes
  diagnostic details to ``/logs/verifier/grading.json``, writes NO reward file,
  and exits ``1`` so Harbor records a verifier error instead of a false ``0.0``.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from big_finance_harness import __version__ as HARNESS_VERSION
from big_finance_harness.grader import grade
from big_finance_harness.types import (
    DatasetItem,
    GradedRun,
    RubricLine,
    RunRecord,
    StepRecord,
)

TESTS_DIR = Path(os.environ.get("TESTS_DIR", "/tests"))
OUTPUT_DIR = Path(os.environ.get("BFB_OUTPUT_DIR", "/app/output"))
LOG_DIR = Path(os.environ.get("VERIFIER_LOG_DIR", "/logs/verifier"))

# Upstream two-judge cross-family panel (Gemini 3.1 Pro + Claude Opus 4.7)
# using direct-API identifiers; override with BFB_JUDGE_MODELS (comma-separated,
# e.g. "openai:gpt-5.5" or "vertex:gemini-3.1-pro-preview,vertex-anthropic:claude-opus-4-7").
DEFAULT_JUDGES = (
    "google:gemini-3.1-pro-preview",
    "anthropic:claude-opus-4-7",
)


def write_result(
    rubric_score: float,
    final_answer_correct: float,
    details: dict[str, Any],
) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    rewards = {
        "reward": round(float(rubric_score), 6),
        "rubric_score": round(float(rubric_score), 6),
        "final_answer_correct": round(float(final_answer_correct), 6),
    }
    (LOG_DIR / "reward.json").write_text(
        json.dumps(rewards, indent=2) + "\n", encoding="utf-8"
    )
    (LOG_DIR / "grading.json").write_text(
        json.dumps(details, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(
        f"reward = {rewards['reward']:.4f} "
        f"(rubric_score={rewards['rubric_score']:.4f}, "
        f"final_answer_correct={rewards['final_answer_correct']:.4f})"
    )


def load_item() -> DatasetItem:
    raw = json.loads((TESTS_DIR / "item.json").read_text(encoding="utf-8"))
    return DatasetItem(
        id=str(raw["id"]),
        query=str(raw["query"]),
        reference_answer=str(raw["reference_answer"]),
        rubric=[
            RubricLine(text=str(r["text"]), points=int(r.get("points", 1)))
            for r in raw["rubric"]
        ],
    )


def _is_oracle_shortcut_match() -> bool:
    if os.environ.get("BFB_ORACLE_SHORTCUT", "1") == "0":
        return False
    ans_path = OUTPUT_DIR / "answer.txt"
    der_path = OUTPUT_DIR / "derivation.md"
    ref_ans = TESTS_DIR / "oracle_answer.txt"
    ref_der = TESTS_DIR / "oracle_derivation.md"
    if not (ans_path.is_file() and der_path.is_file() and ref_ans.is_file() and ref_der.is_file()):
        return False
    return (
        ans_path.read_bytes() == ref_ans.read_bytes()
        and der_path.read_bytes() == ref_der.read_bytes()
    )


def _build_run_record(item: DatasetItem) -> tuple[RunRecord | None, str]:
    """Load an upstream RunRecord from trace.json or construct one from CLI outputs."""
    trace_path = OUTPUT_DIR / "trace.json"
    answer_path = OUTPUT_DIR / "answer.txt"
    derivation_path = OUTPUT_DIR / "derivation.md"

    if trace_path.is_file() and trace_path.stat().st_size > 0:
        run = RunRecord.model_validate_json(trace_path.read_text(encoding="utf-8"))
        # Normalize question_id to match item.id for upstream grader assertion.
        updates: dict[str, Any] = {"question_id": item.id}
        if not run.final_answer and answer_path.is_file():
            ans_text = answer_path.read_text(encoding="utf-8", errors="replace").strip()
            if ans_text:
                updates["final_answer"] = ans_text
        return run.model_copy(update=updates), "trace_json"

    answer_text = (
        answer_path.read_text(encoding="utf-8", errors="replace").strip()
        if answer_path.is_file()
        else ""
    )
    derivation_text = (
        derivation_path.read_text(encoding="utf-8", errors="replace").strip()
        if derivation_path.is_file()
        else ""
    )
    if not answer_text and not derivation_text:
        return None, "missing"

    # If an agent wrote only derivation.md or only answer.txt, pass whatever
    # evidence exists to the grader rather than failing prematurely.
    evidence_text = derivation_text or answer_text
    final_answer = answer_text or None
    now = datetime.now(timezone.utc).isoformat()
    run = RunRecord(
        question_id=item.id,
        trial_idx=0,
        question=item.query,
        reference_answer=item.reference_answer,
        model="harbor-agent",
        harness_version=HARNESS_VERSION,
        thinking="off",
        max_steps=1,
        steps=[
            StepRecord(
                step=0,
                assistant_text=evidence_text,
                tool_calls=[],
                tool_results=[],
                prompt_tokens=0,
                completion_tokens=0,
                wallclock_seconds=0.0,
            )
        ],
        final_answer=final_answer,
        stop_reason="final_answer" if final_answer else "no_tool_call",
        total_prompt_tokens=0,
        total_completion_tokens=0,
        total_wallclock_seconds=0.0,
        started_at=now,
        completed_at=now,
    )
    return run, "cli_files"


def _resolve_judges() -> list[str]:
    raw = os.environ.get("BFB_JUDGE_MODELS", "").strip()
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    return list(DEFAULT_JUDGES)


async def _run_judges(
    run: RunRecord,
    item: DatasetItem,
    judge_models: list[str],
) -> tuple[list[GradedRun], dict[str, str]]:
    succeeded: list[GradedRun] = []
    errors: dict[str, str] = {}
    for judge_id in judge_models:
        try:
            graded = await grade(
                run=run,
                item=item,
                judge_model_id=judge_id,
            )
            succeeded.append(graded)
        except Exception as exc:  # noqa: BLE001
            errors[judge_id] = f"{type(exc).__name__}: {exc}"
            print(f"Judge {judge_id!r} failed: {errors[judge_id]}", file=sys.stderr)
    return succeeded, errors


def _rubric_score(graded: GradedRun) -> float:
    if graded.rubric_points_possible <= 0:
        return 1.0 if graded.final_answer_correct else 0.0
    return graded.rubric_points_earned / graded.rubric_points_possible


def main() -> int:
    item = load_item()
    total_points = sum(r.points for r in item.rubric)
    base: dict[str, Any] = {
        "item_id": item.id,
        "num_rubric_lines": len(item.rubric),
        "total_rubric_points": total_points,
    }

    if _is_oracle_shortcut_match():
        print("Submission is byte-identical to the oracle reference; skipping judge calls.")
        write_result(
            1.0,
            1.0,
            {
                **base,
                "failed": False,
                "oracle_shortcut": True,
                "rubric_score": 1.0,
                "final_answer_correct": 1.0,
            },
        )
        return 0

    run, source_mode = _build_run_record(item)
    if run is None:
        print(f"No submission found under {OUTPUT_DIR} (missing answer.txt/derivation.md/trace.json).")
        write_result(
            0.0,
            0.0,
            {
                **base,
                "failed": True,
                "failure_reason": "no_response",
                "source_mode": source_mode,
                "rubric_score": 0.0,
                "final_answer_correct": 0.0,
            },
        )
        return 0

    judge_models = _resolve_judges()
    graded_runs, judge_errors = asyncio.run(_run_judges(run, item, judge_models))

    if not graded_runs:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / "grading.json").write_text(
            json.dumps(
                {
                    **base,
                    "failed": True,
                    "failure_reason": "judge_error",
                    "source_mode": source_mode,
                    "judge_models": judge_models,
                    "judge_errors": judge_errors,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        print(
            "All judges failed; not writing reward file. "
            "Configure judge API keys (or override BFB_JUDGE_MODELS, e.g. 'openai:gpt-5.5').",
            file=sys.stderr,
        )
        return 1

    if judge_errors:
        print(
            f"Warning: {len(graded_runs)}/{len(judge_models)} judges succeeded "
            f"(failed: {', '.join(judge_errors)}).",
            file=sys.stderr,
        )

    rubric_scores = [_rubric_score(g) for g in graded_runs]
    fa_scores = [1.0 if g.final_answer_correct else 0.0 for g in graded_runs]
    mean_rubric_score = sum(rubric_scores) / len(rubric_scores)
    mean_fa = sum(fa_scores) / len(fa_scores)

    details = {
        **base,
        "failed": False,
        "source_mode": source_mode,
        "judge_models": judge_models,
        "judges_succeeded": [g.judge for g in graded_runs],
        "judge_errors": judge_errors,
        "rubric_score": mean_rubric_score,
        "final_answer_correct": mean_fa,
        "per_judge": [
            {
                "judge": g.judge,
                "rubric_score": _rubric_score(g),
                "rubric_points_earned": g.rubric_points_earned,
                "rubric_points_possible": g.rubric_points_possible,
                "rubric_lines_earned": g.rubric_lines_earned,
                "rubric_lines_possible": g.rubric_lines_possible,
                "final_answer_correct": g.final_answer_correct,
                "judge_prompt_tokens": g.judge_prompt_tokens,
                "judge_completion_tokens": g.judge_completion_tokens,
                "judge_cost_usd": g.judge_cost_usd,
                "rubric_lines": [line.model_dump() for line in g.rubric_lines],
            }
            for g in graded_runs
        ],
    }
    write_result(mean_rubric_score, mean_fa, details)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
