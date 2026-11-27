# BigFinanceBench -> Harbor Adapter

## Overview

This adapter converts **BigFinanceBench** ([Rogo Technologies](https://bigfinancebench.com/), [arXiv:2606.03829](https://arxiv.org/abs/2606.03829)) into Harbor task directories for evaluating financial-research agents on auditable, multi-step financial derivations.

- **Benchmark**: BigFinanceBench (`RogoAI/big-finance-benchmark`, Apache-2.0 harness / CC BY 4.0 public dataset)
- **Public Dataset Size**: 50 stratified items (`data/big_finance_subset.jsonl`, pinned at HF commit `139d5a18fe3ae3203332e1ffd173dfd525e96e31`; the remaining 878 of 928 items are held back by the authors and can be converted via `--data-path` if access is granted)
- **Parity Subset (`--split parity`)**: 10 tasks (20%), deterministically stratified across 4 total-rubric-point quartiles (`seed = 0`)
- **Primary Metric (`reward`)**: Point-weighted `rubric_score` in `[0, 1]`, averaged across the configured LLM judge panel (also records `final_answer_correct` in `/logs/verifier/reward.json`)
- **Verification**: Isolated separate verifier container (`environment_mode = "separate"`) running the unmodified upstream `big_finance_harness.grader.grade` (pinned at `685f1bfcc6a97cea3d396f37c36bc415db3cb064`)

## What is BigFinanceBench?

BigFinanceBench is a workflow-grounded benchmark of 928 expert-authored open-ended financial-research tasks (50 publicly released in a difficulty- and workflow-stratified subset). Each item pairs a ground-truth reference answer with a point-weighted rubric that decomposes the analyst's derivation into independently verifiable steps (source selection, period and accounting definition, assumptions, intermediate calculations, and final figure).

- **Paper**: *BigFinanceBench: A Workflow-Grounded Benchmark for Financial-Research Agents* ([arXiv:2606.03829](https://arxiv.org/abs/2606.03829))
- **Website**: [bigfinancebench.com](https://bigfinancebench.com/)
- **Upstream Repository**: [Rogo-Technologies/big-finance-benchmark](https://github.com/Rogo-Technologies/big-finance-benchmark)
- **Hugging Face Dataset**: [RogoAI/big-finance-benchmark](https://huggingface.co/datasets/RogoAI/big-finance-benchmark)

## Adapter Features

- **Unmodified Upstream Grader**: Installs pinned `big-finance-harness` (`685f1bfcc6a97cea3d396f37c36bc415db3cb064`) into `/opt/bfb-env` and runs verification in a fresh separate container (`environment_mode = "separate"`) so agents cannot tamper with grading code or inspect rubrics.
- **Zero Benchmark Data Leakage**: Removes the cloned upstream repository (including `data/` and `grades/`) during Docker image build; task rubrics and reference answers exist only in `/tests/` (mounted exclusively during verification).
- **Custom Upstream-Faithful Agent (`BigFinanceAgent`)**: Implements `big_finance_bench.agent:BigFinanceAgent` (Scenario 3) wrapping `big_finance_harness.agent.run_question` with the exact upstream `SYSTEM_PROMPT`, 4 tools (`web_search`, `edgar_search`, `fetch_url`, `python_exec`), and `final_answer`. Outputs `/app/output/trace.json` (`RunRecord`) so parity grading consumes the exact same trace structure as upstream.
- **Standard CLI Agent Support**: Provides CLI tool wrappers under `/app/tools/` (`edgar_search.py`, `web_search.py`, `fetch_url.py`) backed by the exact upstream tool implementations (including SEC User-Agent checks, PyMuPDF PDF extraction, BM25 retrieval, SSRF protection, and blocked-URL anti-contamination) so agents like `claude-code`, `codex`, and `terminus-2` work out of the box by writing `/app/output/answer.txt` and `/app/output/derivation.md`.
- **Two-Judge Rubric & Final-Answer Metrics**: Reports `reward` (= `rubric_score`), `rubric_score`, and `final_answer_correct` in `/logs/verifier/reward.json`, plus full per-rubric judge explanations in `/logs/verifier/grading.json`.
- **Offline Oracle Verification**: `solution/solve.sh` writes both the reference answer and a complete step-by-step oracle derivation. By default (`BFB_ORACLE_SHORTCUT=1`), byte-identical oracle artifacts score `1.0` without API calls; set `BFB_ORACLE_SHORTCUT=0` to verify oracle solutions through live LLM judges.

## Generated Task Structure

```text
datasets/big-finance-bench/
└── big-finance-bench-<item-id>/
    ├── task.toml                       # Task config, separate verifier, artifact & env wiring
    ├── instruction.md                  # Verbatim <query>, tool usage, and /app/output/ contract
    ├── environment/
    │   ├── Dockerfile                  # python:3.12-slim + pinned /opt/bfb-env + /app/tools/
    │   └── tools/
    │       ├── edgar_search.py         # CLI wrapper for upstream EdgarSearchTool
    │       ├── web_search.py           # CLI wrapper for upstream WebSearchTool
    │       └── fetch_url.py            # CLI wrapper for upstream FetchUrlTool
    ├── solution/
    │   ├── solve.sh                    # Copies oracle_answer.txt & oracle_derivation.md to /app/output/
    │   ├── oracle_answer.txt           # Ground-truth reference answer
    │   └── oracle_derivation.md        # Step-by-step auditable derivation covering all rubric lines
    └── tests/
        ├── test.sh                     # Cleans empty env vars and runs /opt/bfb-env/bin/python /tests/grade.py
        ├── grade.py                    # Upstream big_finance_harness.grader.grade wrapper -> reward.json
        ├── item.json                   # Sanitized question, reference_answer, and rubric (verifier-only)
        ├── oracle_answer.txt           # Byte-identical oracle reference for shortcut check
        └── oracle_derivation.md        # Byte-identical oracle reference for shortcut check
```

## Run Evaluation / Harness

### 1. From the Harbor Registry (recommended once published)

```bash
# Full public dataset
harbor run -d rogo-ai/big-finance-bench -a claude-code -m anthropic/claude-sonnet-4-6

# Parity subset
harbor run -d rogo-ai/big-finance-bench@parity -a claude-code -m anthropic/claude-sonnet-4-6
```

### 2. Local Oracle Verification (no API keys required)

```bash
# Using the reference YAML config (default agent: oracle)
harbor run -c src/big-finance-bench/run_big-finance-bench.yaml

# Or directly against a local generated directory
harbor run -p datasets/big-finance-bench -a oracle -n 4

# Single-task smoke test
harbor trial start -p datasets/big-finance-bench/big-finance-bench-bf-0a8c20169a -a oracle
```

### 3. Local Run with Custom Upstream Agent (`BigFinanceAgent`)

```bash
export OPENAI_API_KEY=...
export SERP_API_KEY=...                 # or TAVILY_API_KEY=...
export SEC_EDGAR_USER_AGENT="Your Name your@email.com"
export BFB_JUDGE_MODELS="openai:gpt-5.5" # or default two-judge panel (needs GEMINI_API_KEY + ANTHROPIC_API_KEY)

PYTHONPATH="$PWD/src/big-finance-bench/src" harbor run \
  -p datasets/big-finance-bench \
  --agent-import-path "big_finance_bench.agent:BigFinanceAgent" \
  -m "openai/gpt-5.4-mini" \
  -n 4
```

### 4. Local Run on Daytona Cloud Sandboxes

```bash
export DAYTONA_API_KEY=...
harbor run -p datasets/big-finance-bench -a oracle --env daytona -n 10
```

## Usage: Create Task Directories

Run from `src/big-finance-bench/`:

```bash
cd src/big-finance-bench

# Generate all 50 public tasks into ../../datasets/big-finance-bench
uv run big-finance-bench --output-dir ../../datasets/big-finance-bench

# Generate only the 10-task stratified parity subset
uv run big-finance-bench --split parity --output-dir ../../datasets/big-finance-bench-parity

# Generate a small smoke-test subset or specific task IDs
uv run big-finance-bench --limit 3 --overwrite --output-dir ../../datasets/big-finance-bench
uv run big-finance-bench --task-ids bf-0a8c20169a bf-0e2b33b21b --overwrite --output-dir ../../datasets/big-finance-bench

# Use a local JSONL file (e.g., offline copy or the full 928-item release if granted access)
uv run big-finance-bench --data-path /path/to/big_finance_subset.jsonl --overwrite --output-dir ../../datasets/big-finance-bench
```

## Comparison with Original Benchmark (Parity)

*Status: WIP — parity experiments will be executed after confirming the parity plan (model, judge panel, subset, and run count) on the PR.*

| Agent | Model | Metric | Number of Runs | Dataset Size | Original Performance | Harbor Performance |
|-------|-------|--------|----------------|--------------|----------------------|--------------------|
| `big-finance-harness@1.1.0` | TBD | `rubric_score` | 3 | 10 (20% stratified) | TBD | TBD |
| `big-finance-harness@1.1.0` | TBD | `final_answer_correct` | 3 | 10 (20% stratified) | TBD | TBD |

### Reproduction Commands

```bash
# 1. Generate the deterministic 10-task stratified parity subset
cd src/big-finance-bench
uv run big-finance-bench --split parity --overwrite --output-dir ../../datasets/big-finance-bench-parity

# 2. Harbor side (3 runs with identical model, judge, and search credentials)
cd ../..
PYTHONPATH="$PWD/src/big-finance-bench/src" harbor run \
  -c src/big-finance-bench/run_big-finance-bench_parity.yaml

# 3. Original side (using the exact same 10 item IDs exported to parity_subset.jsonl)
git clone https://github.com/Rogo-Technologies/big-finance-benchmark.git /tmp/bfb-orig
cd /tmp/bfb-orig && git checkout 685f1bfcc6a97cea3d396f37c36bc415db3cb064
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python scripts/run_eval_set.py \
  --dataset /path/to/parity_subset.jsonl \
  --run-id harbor-parity-run1 \
  --kind dry_run \
  --models "<label>=<provider:snapshot>" \
  --judge "<judge-model-id>"
```

## Notes & Caveats

- **Public Subset Scope**: BigFinanceBench comprises 928 questions in total, of which Rogo Technologies publicly releases a 50-item stratified subset (`data/big_finance_subset.jsonl`, CC BY 4.0). This adapter targets the 50 public items by default and supports arbitrary local JSONL files (including the full 928-item set) via `--data-path`.
- **Live External Data Dependency**: Questions require retrieving public SEC EDGAR filings and web pages at evaluation time (`network_mode = "public"`). Web search requires `SERP_API_KEY` (preferred) or `TAVILY_API_KEY`, and SEC EDGAR requires `SEC_EDGAR_USER_AGENT="Your Name your@email.com"`.
- **Judge Panel & Direct API Mapping**: Upstream's headline leaderboard evaluates a two-judge cross-family mean (`vertex:gemini-3.1-pro-preview` and `vertex-anthropic:claude-opus-4-7`). For portability without GCP Vertex setup, `grade.py` defaults to their direct-API equivalents (`google:gemini-3.1-pro-preview,anthropic:claude-opus-4-7`) and supports overriding `BFB_JUDGE_MODELS` (including Vertex or single-judge `openai:gpt-5.5`) plus custom `*_BASE_URL` gateways (e.g. 2077ai).
- **Trace vs. CLI Grading**: `BigFinanceAgent` writes `/app/output/trace.json` (`RunRecord`), matching upstream trace grading verbatim. Standard Harbor CLI agents write `/app/output/answer.txt` and `/app/output/derivation.md`, which `grade.py` wraps into a single-step `RunRecord` passed to the same unmodified upstream grader.
- **Oracle Verification Mode**: By default `BFB_ORACLE_SHORTCUT=1` verifies byte-identical oracle artifacts without judge API calls; set `BFB_ORACLE_SHORTCUT=0` with valid judge keys to validate oracle solutions against live LLM judges.
- **Anti-Contamination**: Upstream's `blocked_urls` checks remain active in the tool wrappers and `BigFinanceAgent`; benchmark data files are removed from the Docker image during build.

## Installation / Prerequisites

- Python `>= 3.12` and [`uv`](https://docs.astral.sh/uv/)
- [`harbor`](https://github.com/harbor-framework/harbor) CLI (`uv tool install harbor`)
- Container runtime: Docker (local or GitHub Codespaces) **or** a cloud sandbox provider such as Daytona (`DAYTONA_API_KEY`)
- Required environment variables for non-oracle agent runs:
  - Agent & judge model credentials (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, or gateway keys + `*_BASE_URL`)
  - Search & filing credentials: `SERP_API_KEY` (or `TAVILY_API_KEY`) and `SEC_EDGAR_USER_AGENT`

## Troubleshooting

- **Verifier exits non-zero with no reward file (`judge_error`)**: Check `/logs/verifier/grading.json` for the exact provider error. Ensure the API keys matching `BFB_JUDGE_MODELS` are exported on the host, or set `export BFB_JUDGE_MODELS="openai:gpt-5.5"` if you only have an OpenAI-compatible key.
- **SEC EDGAR `403 Forbidden` or missing User-Agent**: Set `export SEC_EDGAR_USER_AGENT="Your Name your@email.com"` before running `harbor run`.
- **`web_search` error about missing key**: Export either `SERP_API_KEY` or `TAVILY_API_KEY`.
- **Running oracle without any API keys**: Ensure `BFB_ORACLE_SHORTCUT` is unset or `1` (the default). All `[verifier.env]` keys use `${VAR:-}` syntax so unset keys will not block oracle execution.

## Citation

```bibtex
@article{wang2026bigfinancebench,
  title={BigFinanceBench: A Workflow-Grounded Benchmark for Financial-Research Agents},
  author={Wang, Alex and Meinhardt, Georg and Katz, Jacob and Kim, Joseph H. and Chaudhary, Pratyush K. and Blagden, Chase and Xu, Eric},
  journal={arXiv preprint arXiv:2606.03829},
  year={2026}
}
```

## Authors & Contributions

- **Adapter Builder**: MichaelCao0 (`139663530+MichaelCao0@users.noreply.github.com`)
- **Original Benchmark Authors**: Alex Wang, Georg Meinhardt, Jacob Katz, Joseph H. Kim, Pratyush K. Chaudhary, Chase Blagden, Eric Xu (Rogo Technologies)
