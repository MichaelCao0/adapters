"""Unit tests for the BigFinanceBench Harbor adapter."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from big_finance_bench.adapter import (
    BigFinanceBenchAdapter,
    build_oracle_derivation,
    parity_subset,
    registry_task_name_for,
    task_dir_name_for,
)
from big_finance_bench.agent import extract_raw_query, normalize_model_id

ADAPTER_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ADAPTER_ROOT / "src" / "big_finance_bench" / "task-template"


def _sample_items(n: int = 12) -> list[dict]:
    items = []
    for i in range(n):
        items.append(
            {
                "id": f"bf-{i:08x}",
                "query": f"Compute FY2024 operating margin for TestCorp {i}. Round to 2 decimals.",
                "reference_answer": f"{10 + i}.25%",
                "rubric": [
                    {"text": f"Extracts FY2024 revenue = ${100 + i}M.", "points": 2},
                    {"text": f"Extracts FY2024 operating income = ${10 + i}.25M.", "points": 3},
                    {"text": f"Calculates margin = {10 + i}.25%.", "points": 5 + i},
                ],
                "evaluation_only": True,
                "do_not_train": True,
            }
        )
    return items


def test_task_generation_and_schema(tmp_path: Path) -> None:
    data_path = tmp_path / "subset.jsonl"
    items = _sample_items(12)
    data_path.write_text(
        "\n".join(json.dumps(it) for it in items) + "\n", encoding="utf-8"
    )

    out_dir = tmp_path / "datasets" / "big-finance-bench"
    adapter = BigFinanceBenchAdapter(out_dir, data_path=data_path)
    created = adapter.run()
    assert len(created) == 12

    sample_dir = out_dir / task_dir_name_for(items[0]["id"])
    assert (sample_dir / "task.toml").is_file()
    assert (sample_dir / "instruction.md").is_file()
    assert (sample_dir / "environment" / "Dockerfile").is_file()
    assert (sample_dir / "environment" / "tools" / "edgar_search.py").is_file()
    assert (sample_dir / "environment" / "tools" / "web_search.py").is_file()
    assert (sample_dir / "environment" / "tools" / "fetch_url.py").is_file()
    assert (sample_dir / "solution" / "solve.sh").is_file()
    assert (sample_dir / "tests" / "test.sh").is_file()
    assert (sample_dir / "tests" / "grade.py").is_file()
    assert (sample_dir / "tests" / "item.json").is_file()

    # Validate TOML parses cleanly and carries required Harbor [task] fields.
    cfg = tomllib.loads((sample_dir / "task.toml").read_text(encoding="utf-8"))
    assert cfg["task"]["name"] == registry_task_name_for(items[0]["id"])
    assert len(cfg["task"]["authors"]) == 7
    assert cfg["verifier"]["environment_mode"] == "separate"
    assert cfg["artifacts"] == ["/app/output"]

    # Instruction wraps exact query for BigFinanceAgent extraction.
    instr = (sample_dir / "instruction.md").read_text(encoding="utf-8")
    assert extract_raw_query(instr) == items[0]["query"]

    # Item JSON has no canary strings.
    item_json = json.loads((sample_dir / "tests" / "item.json").read_text(encoding="utf-8"))
    assert "benchmark_canary" not in item_json
    assert item_json["reference_answer"] == items[0]["reference_answer"]


def test_parity_split_deterministic_and_stratified() -> None:
    items = _sample_items(20)
    s1 = parity_subset(items, parity_size=8, seed=0)
    s2 = parity_subset(list(reversed(items)), parity_size=8, seed=0)
    assert [x["id"] for x in s1] == [x["id"] for x in s2]
    assert len(s1) == 8


def test_normalize_model_id() -> None:
    assert normalize_model_id("openai/gpt-5.4-mini") == "openai:gpt-5.4-mini"
    assert normalize_model_id("anthropic/claude-opus-4-7") == "anthropic:claude-opus-4-7"
    assert normalize_model_id("google/gemini-3.1-pro-preview") == "google:gemini-3.1-pro-preview"
    assert normalize_model_id("gemini/gemini-3.1-pro-preview") == "google:gemini-3.1-pro-preview"
    assert normalize_model_id("gateway:deepseek/deepseek-v4-pro") == "gateway:deepseek/deepseek-v4-pro"
    assert normalize_model_id("openai:gpt-5.5") == "openai:gpt-5.5"


def test_oracle_solve_and_grade_shortcut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_path = tmp_path / "subset.jsonl"
    items = _sample_items(1)
    data_path.write_text(json.dumps(items[0]) + "\n", encoding="utf-8")

    out_dir = tmp_path / "tasks"
    BigFinanceBenchAdapter(out_dir, data_path=data_path).run()
    task_dir = out_dir / task_dir_name_for(items[0]["id"])

    # Simulate oracle solve.sh writing into a sandboxed output directory.
    app_output = tmp_path / "app_output"
    app_output.mkdir()
    (app_output / "answer.txt").write_bytes((task_dir / "solution" / "oracle_answer.txt").read_bytes())
    (app_output / "derivation.md").write_bytes((task_dir / "solution" / "oracle_derivation.md").read_bytes())

    log_dir = tmp_path / "logs"

    # Provide lightweight stub modules for big_finance_harness so grade.py can
    # be tested without installing the container-side virtualenv on the host.
    class _StubModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)
        def model_dump(self):
            return self.__dict__
        def model_copy(self, update=None):
            d = dict(self.__dict__)
            if update:
                d.update(update)
            return _StubModel(**d)

    stub_pkg = SimpleNamespace(__version__="1.1.0")
    stub_types = SimpleNamespace(
        DatasetItem=_StubModel,
        GradedRun=_StubModel,
        RubricLine=_StubModel,
        RunRecord=_StubModel,
        StepRecord=_StubModel,
    )

    async def _fake_grade(**kwargs):
        raise AssertionError("Judge should not be called on byte-identical oracle shortcut")

    stub_grader = SimpleNamespace(grade=_fake_grade)

    monkeypatch.setitem(sys.modules, "big_finance_harness", stub_pkg)
    monkeypatch.setitem(sys.modules, "big_finance_harness.types", stub_types)
    monkeypatch.setitem(sys.modules, "big_finance_harness.grader", stub_grader)
    monkeypatch.setenv("TESTS_DIR", str(task_dir / "tests"))
    monkeypatch.setenv("BFB_OUTPUT_DIR", str(app_output))
    monkeypatch.setenv("VERIFIER_LOG_DIR", str(log_dir))
    monkeypatch.setenv("BFB_ORACLE_SHORTCUT", "1")

    spec = importlib.util.spec_from_file_location("bfb_grade", task_dir / "tests" / "grade.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rc = mod.main()
    assert rc == 0
    rewards = json.loads((log_dir / "reward.json").read_text(encoding="utf-8"))
    assert rewards == {"reward": 1.0, "rubric_score": 1.0, "final_answer_correct": 1.0}


def test_grade_missing_and_two_judge_aggregation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_path = tmp_path / "subset.jsonl"
    items = _sample_items(1)
    data_path.write_text(json.dumps(items[0]) + "\n", encoding="utf-8")

    out_dir = tmp_path / "tasks"
    BigFinanceBenchAdapter(out_dir, data_path=data_path).run()
    task_dir = out_dir / task_dir_name_for(items[0]["id"])

    class _StubModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)
        def model_dump(self):
            return self.__dict__
        def model_copy(self, update=None):
            d = dict(self.__dict__)
            if update:
                d.update(update)
            return _StubModel(**d)

    stub_pkg = SimpleNamespace(__version__="1.1.0")
    stub_types = SimpleNamespace(
        DatasetItem=_StubModel,
        GradedRun=_StubModel,
        RubricLine=_StubModel,
        RunRecord=_StubModel,
        StepRecord=_StubModel,
    )

    calls = []

    async def _mock_grade(*, run, item, judge_model_id):
        calls.append(judge_model_id)
        if judge_model_id == "google:gemini-3.1-pro-preview":
            return _StubModel(
                judge=judge_model_id,
                rubric_points_earned=8,
                rubric_points_possible=10,
                rubric_lines_earned=2,
                rubric_lines_possible=3,
                final_answer_correct=True,
                judge_prompt_tokens=100,
                judge_completion_tokens=50,
                judge_cost_usd=0.01,
                rubric_lines=[],
            )
        return _StubModel(
            judge=judge_model_id,
            rubric_points_earned=6,
            rubric_points_possible=10,
            rubric_lines_earned=2,
            rubric_lines_possible=3,
            final_answer_correct=False,
            judge_prompt_tokens=120,
            judge_completion_tokens=40,
            judge_cost_usd=0.02,
            rubric_lines=[],
        )

    stub_grader = SimpleNamespace(grade=_mock_grade)
    monkeypatch.setitem(sys.modules, "big_finance_harness", stub_pkg)
    monkeypatch.setitem(sys.modules, "big_finance_harness.types", stub_types)
    monkeypatch.setitem(sys.modules, "big_finance_harness.grader", stub_grader)
    monkeypatch.setenv("TESTS_DIR", str(task_dir / "tests"))

    # Case 1: empty output directory -> reward 0.0
    empty_out = tmp_path / "empty_out"
    empty_out.mkdir()
    log1 = tmp_path / "logs1"
    monkeypatch.setenv("BFB_OUTPUT_DIR", str(empty_out))
    monkeypatch.setenv("VERIFIER_LOG_DIR", str(log1))

    spec = importlib.util.spec_from_file_location("bfb_grade_1", task_dir / "tests" / "grade.py")
    assert spec and spec.loader
    mod1 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod1)
    assert mod1.main() == 0
    assert json.loads((log1 / "reward.json").read_text())["reward"] == 0.0

    # Case 2: non-oracle CLI submission -> two-judge mean (0.8 + 0.6)/2 = 0.7, FA = 0.5
    cli_out = tmp_path / "cli_out"
    cli_out.mkdir()
    (cli_out / "answer.txt").write_text("10.25%\n", encoding="utf-8")
    (cli_out / "derivation.md").write_text("Revenue $100M, OpInc $10.25M -> 10.25%.\n", encoding="utf-8")
    log2 = tmp_path / "logs2"
    monkeypatch.setenv("BFB_OUTPUT_DIR", str(cli_out))
    monkeypatch.setenv("VERIFIER_LOG_DIR", str(log2))

    spec2 = importlib.util.spec_from_file_location("bfb_grade_2", task_dir / "tests" / "grade.py")
    assert spec2 and spec2.loader
    mod2 = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(mod2)
    assert mod2.main() == 0
    rewards2 = json.loads((log2 / "reward.json").read_text())
    assert rewards2["reward"] == pytest.approx(0.7)
    assert rewards2["rubric_score"] == pytest.approx(0.7)
    assert rewards2["final_answer_correct"] == pytest.approx(0.5)
    assert len(calls) == 2
