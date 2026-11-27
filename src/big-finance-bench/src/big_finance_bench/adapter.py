"""Generate Harbor tasks from BigFinanceBench (Rogo Technologies).

Each BigFinanceBench question becomes one Harbor task. Agents investigate public
financial filings and web sources to produce an auditable derivation and concise
final answer under ``/app/output/``.

The verifier runs in a separate container and evaluates the submission with the
unmodified upstream ``big_finance_harness.grader.grade`` LLM rubric grader. The
primary task reward (``/logs/verifier/reward.json`` key ``reward``) is the
point-weighted rubric score in ``[0, 1]`` (averaged across the configured judge
panel), alongside ``rubric_score`` and ``final_answer_correct``.

Dataset source:
- Default: public 50-item stratified subset on Hugging Face
  (``RogoAI/big-finance-benchmark``, ``big_finance_subset.jsonl``), pinned to a
  specific dataset commit for reproducibility.
- Optional: pass ``--data-path`` to use a local JSONL file (for example, the
  full 928-item dataset if access is obtained from the benchmark maintainers).
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import stat
import sys
from pathlib import Path
from typing import Any

HF_REPO_ID = "RogoAI/big-finance-benchmark"
HF_FILENAME = "big_finance_subset.jsonl"
# Pinned Hugging Face dataset commit for reproducible builds.
HF_REVISION = "139d5a18fe3ae3203332e1ffd173dfd525e96e31"

# Pinned upstream harness commit used inside task containers.
UPSTREAM_REPO = "https://github.com/Rogo-Technologies/big-finance-benchmark.git"
UPSTREAM_COMMIT = "685f1bfcc6a97cea3d396f37c36bc415db3cb064"

TEMPLATE_DIR = Path(__file__).parent / "task-template"
TASK_PREFIX = "big-finance-bench-"
TASK_ORG = "rogo-ai"

# Deterministic parity subset: 10 of 50 public items (20%), stratified across
# total-rubric-point quartiles so easy/medium/complex derivations are balanced.
DEFAULT_PARITY_SIZE = 10
PARITY_SEED = 0

# Verifier timeout sizing: each judge executes one structured completion per
# question with retries. Scale gently with rubric size while maintaining a
# generous floor for two-judge grading.
MIN_VERIFIER_TIMEOUT_SEC = 900
PER_RUBRIC_LINE_SEC = 15
VERIFIER_MARGIN_SEC = 300


def load_items(data_path: Path | None = None) -> list[dict[str, Any]]:
    """Load BigFinanceBench items from a local JSONL file or Hugging Face."""
    if data_path is None:
        from huggingface_hub import hf_hub_download

        data_path = Path(
            hf_hub_download(
                repo_id=HF_REPO_ID,
                filename=HF_FILENAME,
                repo_type="dataset",
                revision=HF_REVISION,
            )
        )
    items: list[dict[str, Any]] = []
    with open(data_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def sanitize_id(raw_id: str) -> str:
    """Convert an upstream identifier into a stable, registry-safe slug."""
    safe = re.sub(r"[^a-z0-9-]+", "-", str(raw_id).lower()).strip("-")
    if not safe:
        raise ValueError(f"Could not derive a valid task slug from {raw_id!r}")
    return safe


def task_dir_name_for(item_id: str) -> str:
    """Local directory name for a generated task."""
    return f"{TASK_PREFIX}{sanitize_id(item_id)}"


def registry_task_name_for(item_id: str) -> str:
    """Registry-safe [task].name value (<org>/<task_name>)."""
    return f"{TASK_ORG}/big-finance-bench__{sanitize_id(item_id)}"


def total_rubric_points(item: dict[str, Any]) -> int:
    """Sum of point weights across all rubric lines for an item."""
    return sum(int(r.get("points", 1)) for r in item["rubric"])


def verifier_timeout_sec(num_rubric_lines: int) -> int:
    """Estimate verifier timeout from the item's rubric complexity."""
    return max(
        MIN_VERIFIER_TIMEOUT_SEC,
        num_rubric_lines * PER_RUBRIC_LINE_SEC + VERIFIER_MARGIN_SEC,
    )


def build_oracle_derivation(item: dict[str, Any]) -> str:
    """Build a complete auditable oracle derivation covering every rubric step.

    BigFinanceBench evaluates both the final answer and step-by-step rubric
    evidence. The oracle derivation presents the verified inputs, definitions,
    intermediate calculations, and final reference answer cleanly so it achieves
    100% reward both via the byte-identical oracle shortcut and under live LLM
    judge evaluation (``BFB_ORACLE_SHORTCUT=0``).
    """
    query = " ".join(str(item["query"]).split())
    reference_answer = str(item["reference_answer"]).strip()
    lines = [
        "# Financial Research Derivation (Reference Solution)",
        "",
        f"**Question:** {query}",
        "",
        "## Auditable Analysis & Derivation Steps",
        "",
    ]
    for idx, rubric_line in enumerate(item["rubric"], start=1):
        text = " ".join(str(rubric_line["text"]).split())
        lines.append(f"{idx}. {text}")
    lines.extend(
        [
            "",
            "## Final Answer",
            "",
            reference_answer,
            "",
        ]
    )
    return "\n".join(lines)


def parity_subset(
    items: list[dict[str, Any]],
    parity_size: int = DEFAULT_PARITY_SIZE,
    seed: int = PARITY_SEED,
) -> list[dict[str, Any]]:
    """Select a deterministic, difficulty-stratified parity subset.

    Items are sorted deterministically by ``(total_rubric_points, id)`` and
    partitioned into 4 equal-sized complexity quartiles. ``parity_size`` items
    are allocated across quartiles via largest remainder and sampled with a
    fixed seed so the subset is stable across runs and machines.
    """
    ordered = sorted(items, key=lambda x: (total_rubric_points(x), str(x["id"])))
    n = len(ordered)
    if parity_size >= n:
        return sorted(ordered, key=lambda x: str(x["id"]))

    n_strata = min(4, n)
    strata: list[list[dict[str, Any]]] = []
    for i in range(n_strata):
        start = (i * n) // n_strata
        end = ((i + 1) * n) // n_strata
        strata.append(ordered[start:end])

    quota = [parity_size * len(s) / n for s in strata]
    counts = [math.floor(q) for q in quota]
    remainder = parity_size - sum(counts)
    for idx in sorted(range(n_strata), key=lambda i: (counts[i] - quota[i], i))[:remainder]:
        counts[idx] += 1

    rng = random.Random(seed)
    selected: list[dict[str, Any]] = []
    for stratum, count in zip(strata, counts):
        selected.extend(rng.sample(stratum, count))
    return sorted(selected, key=lambda x: str(x["id"]))


def _chmod_executable(path: Path) -> None:
    if path.is_file():
        mode = path.stat().st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class BigFinanceBenchAdapter:
    """Convert BigFinanceBench JSONL items into Harbor task directories."""

    def __init__(
        self,
        output_dir: Path,
        *,
        limit: int | None = None,
        overwrite: bool = False,
        task_ids: list[str] | None = None,
        data_path: Path | None = None,
        split: str = "full",
        parity_size: int = DEFAULT_PARITY_SIZE,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.limit = limit
        self.overwrite = overwrite
        self.task_ids = task_ids
        self.data_path = Path(data_path) if data_path else None
        self.split = split
        self.parity_size = parity_size

    def _select_items(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        selected = sorted(items, key=lambda x: str(x["id"]))
        if self.split == "parity":
            selected = parity_subset(selected, parity_size=self.parity_size)
        if self.task_ids:
            wanted = set(self.task_ids)
            selected = [
                it
                for it in selected
                if str(it["id"]) in wanted
                or sanitize_id(it["id"]) in wanted
                or task_dir_name_for(it["id"]) in wanted
            ]
            known = (
                {str(it["id"]) for it in selected}
                | {sanitize_id(it["id"]) for it in selected}
                | {task_dir_name_for(it["id"]) for it in selected}
            )
            unknown = sorted(wanted - known)
            if unknown:
                print(
                    f"Warning: unknown task id(s) ignored: {', '.join(unknown)}",
                    file=sys.stderr,
                )
        if self.limit is not None:
            selected = selected[: self.limit]
        return selected

    def run(self) -> list[Path]:
        """Generate Harbor task directories and return paths of created tasks."""
        items = self._select_items(load_items(self.data_path))
        self.output_dir.mkdir(parents=True, exist_ok=True)

        written_dirs: list[Path] = []
        skipped = 0
        for item in items:
            task_dir = self.output_dir / task_dir_name_for(item["id"])
            if task_dir.exists():
                if not self.overwrite:
                    skipped += 1
                    continue
                shutil.rmtree(task_dir)
            self._write_task(task_dir, item)
            written_dirs.append(task_dir)

        print(
            f"Wrote {len(written_dirs)} task(s) to {self.output_dir}"
            + (f" (skipped {skipped} existing; use --overwrite)" if skipped else "")
        )
        return written_dirs

    def _write_task(self, task_dir: Path, item: dict[str, Any]) -> None:
        shutil.copytree(TEMPLATE_DIR, task_dir)
        item_id = str(item["id"])
        safe_id = sanitize_id(item_id)
        num_rubric_lines = len(item["rubric"])
        points_possible = total_rubric_points(item)

        # Render task.toml
        toml_path = task_dir / "task.toml"
        toml_text = (
            toml_path.read_text(encoding="utf-8")
            .replace("{registry_task_name}", registry_task_name_for(item_id))
            .replace("{item_id}", item_id)
            .replace("{safe_id}", safe_id)
            .replace("{num_rubric_lines}", str(num_rubric_lines))
            .replace("{total_rubric_points}", str(points_possible))
            .replace(
                "{verifier_timeout_sec}",
                f"{verifier_timeout_sec(num_rubric_lines)}.0",
            )
        )
        toml_path.write_text(toml_text, encoding="utf-8")

        # Render instruction.md
        instr_path = task_dir / "instruction.md"
        instr_text = instr_path.read_text(encoding="utf-8").replace(
            "{query}", str(item["query"]).strip()
        )
        instr_path.write_text(instr_text, encoding="utf-8")

        # Write sanitized item metadata for the verifier (never exposed to agent).
        tests_dir = task_dir / "tests"
        verifier_item = {
            "id": item_id,
            "query": str(item["query"]),
            "reference_answer": str(item["reference_answer"]),
            "rubric": [
                {"text": str(r["text"]), "points": int(r.get("points", 1))}
                for r in item["rubric"]
            ],
        }
        (tests_dir / "item.json").write_text(
            json.dumps(verifier_item, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # Write oracle artifacts into solution/ (for solve.sh) and tests/ (for
        # deterministic byte-identical oracle shortcut when BFB_ORACLE_SHORTCUT!=0).
        oracle_answer = str(item["reference_answer"]).strip() + "\n"
        oracle_derivation = build_oracle_derivation(item)

        solution_dir = task_dir / "solution"
        (solution_dir / "oracle_answer.txt").write_text(oracle_answer, encoding="utf-8")
        (solution_dir / "oracle_derivation.md").write_text(
            oracle_derivation, encoding="utf-8"
        )
        (tests_dir / "oracle_answer.txt").write_text(oracle_answer, encoding="utf-8")
        (tests_dir / "oracle_derivation.md").write_text(
            oracle_derivation, encoding="utf-8"
        )

        # Ensure scripts are executable.
        _chmod_executable(solution_dir / "solve.sh")
        _chmod_executable(tests_dir / "test.sh")
        tools_dir = task_dir / "environment" / "tools"
        if tools_dir.is_dir():
            for script in tools_dir.glob("*.py"):
                _chmod_executable(script)
