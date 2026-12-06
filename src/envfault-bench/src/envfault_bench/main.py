"""CLI entry point: generate EnvFaultBench Harbor task directories."""

from __future__ import annotations

import argparse
from pathlib import Path

from .adapter import DEFAULT_PARITY_SIZE, ECOSYSTEMS, EnvFaultBenchAdapter

# Default output dir: <adapters-repo>/datasets/envfault-bench
DEFAULT_OUTPUT_DIR = (
    Path(__file__).resolve().parents[4] / "datasets" / "envfault-bench"
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate Harbor tasks for EnvFaultBench."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory where generated Harbor task folders will be written.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Generate only the first N selected tasks.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing generated task directories.",
    )
    parser.add_argument(
        "--task-ids",
        nargs="+",
        default=None,
        help="Only generate these instance IDs (upstream ID or local task dir name).",
    )
    parser.add_argument(
        "--split",
        choices=("full", "verified", "parity"),
        default="full",
        help=(
            "Dataset split: 'full' (all 348 certified instances), "
            "'verified' (179 fix_verified=true instances), or "
            "'parity' (stratified parity subset)."
        ),
    )
    parser.add_argument(
        "--ecosystems",
        nargs="+",
        choices=tuple(sorted(ECOSYSTEMS)),
        default=None,
        help="Optional ecosystem filter (python, ts_js, jvm).",
    )
    parser.add_argument(
        "--parity-size",
        type=int,
        default=DEFAULT_PARITY_SIZE,
        help=f"Number of tasks for --split parity (default: {DEFAULT_PARITY_SIZE}).",
    )
    parser.add_argument(
        "--data-path",
        type=Path,
        default=None,
        help="Optional local path to envfaultbench/EnvFaultBench checkout (default: HF snapshot).",
    )
    args = parser.parse_args()

    adapter = EnvFaultBenchAdapter(
        args.output_dir,
        limit=args.limit,
        overwrite=args.overwrite,
        task_ids=args.task_ids,
        data_path=args.data_path,
        split=args.split,
        ecosystems=args.ecosystems,
        parity_size=args.parity_size,
    )
    adapter.run()


if __name__ == "__main__":
    main()
