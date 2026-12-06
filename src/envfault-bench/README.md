# EnvFaultBench -> Harbor Adapter

## Overview

This adapter converts **EnvFaultBench** (*EnvFaultBench: Benchmarking LLM Agents on Software Environment-Fault Troubleshooting*, NeurIPS 2026 Datasets and Benchmarks Track) into standardized Harbor task directories.

- **Upstream Code**: [pkuaiweb/envfault-bench](https://github.com/pkuaiweb/envfault-bench) (pinned commit `aed2d958fd8afa0599a4836bde1121a1061d1398`)
- **Dataset**: [envfaultbench/EnvFaultBench](https://huggingface.co/datasets/envfaultbench/EnvFaultBench) (CC BY 4.0, pinned commit `36a0400ffed28cc2842ebc8d4979b177374e99b1`)
- **Task Count**: **348** certified Dockerized tasks across Python (186), TypeScript/JavaScript (100), and JVM (62); also supports `--split verified` (179 `fix_verified=true` instances) and `--split parity` (35 stratified tasks, ~10%)
- **Verification**: 100% deterministic execution verification (`verify.py` / `verify.js` / `verify.sh`), binary reward (`1` / `0`), zero LLM-as-a-Judge cost

## What is EnvFaultBench?

EnvFaultBench evaluates whether coding agents can diagnose and repair real-world broken software environments — including dependency version conflicts, environment configuration mismatches, stale artifacts, and runtime-state corruption — inside isolated Docker containers. Each instance is grounded in a real GitHub issue across Python, TypeScript/JavaScript, or JVM ecosystems, with a reproducible faulty Dockerfile and an automated verification script. In the NeurIPS 2026 paper, the strongest evaluated model (GPT-5.5) achieves 65.8% resolve rate while zero-shot achieves 10.9%.

## Adapter Features

- **1-to-1 Upstream Environment Fidelity**: Builds directly from each instance's upstream `Dockerfile` and installs the exact upstream opaque `verify` command (`/.eval/verify.<ext>` + `/usr/local/bin/verify`) so agents can iteratively run `verify` while debugging, matching upstream prompt and workflow semantics.
- **Tamper-Proof Harbor Verification**: `tests/test.sh` executes the pristine mounted `/tests/verify.<ext>` script rather than the agent-accessible `/.eval/` copy, preventing agents from passing by modifying `/usr/local/bin/verify` or `/.eval/verify.<ext>`.
- **Automated Oracle Synthesis (`solution/solve.sh`)**: Generates `solve.sh` directly from `fault_pattern.fix_commands`, including persistence of `export VAR=...` commands into `/etc/profile.d/envfault_env.sh` and `/root/.bashrc` so environment-variable repairs carry over into the verifier shell.
- **Flexible Splits & Filtering**: Supports `--split full` (348), `--split verified` (179), `--split parity` (35 stratified by ecosystem and difficulty, `seed = 0`), `--ecosystems {python,ts_js,jvm}`, `--limit`, `--task-ids`, and `--data-path`.
- **Scenario 1 Parity Ready**: Upstream natively supports Claude Code, Codex, and OpenHands, allowing direct apples-to-apples parity runs without custom agent wrappers.

## Generated Task Structure

```text
datasets/envfault-bench/
└── envfault-bench-<instance-id>/
    ├── task.toml                     # Task config, metadata, and ecosystem-calibrated timeouts
    ├── instruction.md                # Upstream prompt with instance Dockerfile, rules, and hints
    ├── environment/
    │   ├── Dockerfile                # Upstream Dockerfile + /.eval/verify.<ext> + /usr/local/bin/verify
    │   └── .eval_verify.<ext>        # Interactive verify script copied into /.eval/ at build time
    ├── solution/
    │   └── solve.sh                  # Oracle script generated from fault_pattern.fix_commands
    └── tests/
        ├── test.sh                   # Executes pristine /tests/verify.<ext> -> reward.txt & reward.json
        └── verify.<ext>              # Pristine upstream verification script (py / js / sh)
```

## Run Evaluation / Harness

### 1. From the Harbor Registry (recommended once published)

```bash
# Full dataset
harbor run -d pkuaiweb/envfault-bench -a claude-code -m anthropic/claude-sonnet-4-6

# Parity subset
harbor run -d pkuaiweb/envfault-bench@parity -a claude-code -m anthropic/claude-sonnet-4-6
```

### 2. Local Oracle Verification

```bash
# Using reference YAML config (default agent: oracle)
harbor run -c src/envfault-bench/run_envfault-bench.yaml

# Single-task smoke test
harbor trial start -p datasets/envfault-bench/envfault-bench-ansible-ansible-42162 -a oracle

# Cloud execution on Daytona (no local Docker needed)
export DAYTONA_API_KEY=...
harbor run -p datasets/envfault-bench -a oracle --env daytona -n 10
```

## Usage: Create Task Directories

Run from `src/envfault-bench/`:

```bash
cd src/envfault-bench

# Generate all 348 certified tasks into ../../datasets/envfault-bench
uv run envfault-bench --output-dir ../../datasets/envfault-bench

# Generate only the 179 fix_verified=true tasks
uv run envfault-bench --split verified --overwrite --output-dir ../../datasets/envfault-bench-verified

# Generate the 35-task stratified parity subset (~10%)
uv run envfault-bench --split parity --overwrite --output-dir ../../datasets/envfault-bench-parity

# Filter by ecosystem, task IDs, or local offline checkout
uv run envfault-bench --ecosystems python --limit 5 --overwrite --output-dir ../../datasets/envfault-bench
uv run envfault-bench --data-path /path/to/EnvFaultBench --overwrite --output-dir ../../datasets/envfault-bench
```

## Comparison with Original Benchmark (Parity)

*Status: WIP — awaiting oracle Docker validation and maintainer confirmation of the parity plan before running parity experiments.*

| Agent | Model | Metric | Number of Runs | Dataset Size | Original Performance | Harbor Performance |
|-------|-------|--------|----------------|--------------|----------------------|--------------------|
| TBD | TBD | `resolve_rate` | 3 | 35 (~10% stratified) | TBD | TBD |

### Reproduction Commands

```bash
# 1. Generate the deterministic 35-task stratified parity subset
cd src/envfault-bench
uv run envfault-bench --split parity --overwrite --output-dir ../../datasets/envfault-bench-parity

# 2. Harbor side (3 runs with pinned agent version and model snapshot)
cd ../..
harbor run -c src/envfault-bench/run_envfault-bench_parity.yaml

# 3. Original side (using the exact same 35 instance IDs)
git clone https://github.com/pkuaiweb/envfault-bench.git /tmp/envfault-orig
cd /tmp/envfault-orig && git checkout aed2d958fd8afa0599a4836bde1121a1061d1398
pip install -r requirements.txt
export ENVFAULT_DATASET_DIR=/path/to/EnvFaultBench
python -m eval.runner --ecosystems python ts_js jvm \
  --agents claude_code \
  --models "<pinned-model-id>" \
  --filter-ids <parity-instance-ids>
```

## Notes & Caveats

- **Oracle Verification Status (`fix_verified`)**: All 348 instances in `data/instances.jsonl` include `fault_pattern.fix_commands`, of which 179 carry `fix_verified: true` upstream (84 Python, 70 TS/JS, 25 JVM). Full Docker oracle testing on the dev machine will confirm which of the remaining 169 pass out of the box and whether any broken/unbuildable instances need oracle fixes or exclusion (documented here once tested).
- **Legacy / EOL Base Images**: 7 instances run `apt-get` on older EOL Debian base images (`python:2.7-slim`, `python:3.6-slim`, `python:3.7-slim`, `node:8-slim`), and CLI agents requiring Node.js >= 18 (e.g., Claude Code / Codex) may require Node installation or an external-runtime agent on very old images. Any unbuildable images discovered during full oracle verification will be documented or excluded per Harbor guidelines.
- **Background Service Instances**: 23 of 348 instances set `requires_running_service: true`; their verification behavior will be audited during oracle testing.
- **Upstream `fix_commands` Quirks**: `fastify_fastify_431` stores literal `\n` escapes inside heredoc fix commands (normalized into real newlines by `adapter.py`), and `rq_rq_1041` specifies a host-side `docker run --memory=2g <image_name> <command>` placeholder (commented out in `solve.sh`; likely requires exclusion if unverifiable in-container).
- **Environment Variable Persistence**: 13 instances include `export VAR=...` commands in `fix_commands`. `solve.sh` persists exported variables to `/etc/profile.d/envfault_env.sh` and `/root/.bashrc`, and both `/usr/local/bin/verify` and `tests/test.sh` source `/etc/profile.d/envfault_env.sh` if present.
- **Anti-Tampering**: Agents can invoke `verify` during debugging (matching upstream's exact feedback loop), while final grading in `tests/test.sh` runs the untouched mounted `/tests/verify.<ext>` script.

## Installation / Prerequisites

- Python `>= 3.12` and [`uv`](https://docs.astral.sh/uv/)
- [`harbor`](https://github.com/harbor-framework/harbor) CLI (`uv tool install harbor`)
- Docker (local / remote dev machine) or Daytona (`DAYTONA_API_KEY`)
- No LLM judge API keys or third-party search keys are required for verification.

## Troubleshooting

- **Docker build failures on EOL base images (`Release file is not valid` / `404` on Debian Buster/Stretch)**: Old Debian mirrors may fail unless pointed to `archive.debian.org`; verify with `--split verified` or inspect individual build logs under `jobs/<job-id>/`.
- **Network slowness on `pip install` / `npm install`**: Builds pull packages from PyPI/npm/Maven Central (`network_mode = "public"`). Increase `timeout_multiplier` in `run_envfault-bench.yaml` if building JVM/Maven tasks on slower connections.
- **Environment variable fixes not picked up in `verify`**: Persist variables in `/etc/profile.d/envfault_env.sh` or `/etc/environment`, which `tests/test.sh` sources before executing `/tests/verify.<ext>`.

## Citation

```bibtex
@inproceedings{zhong2026envfaultbench,
  title={EnvFaultBench: Benchmarking LLM Agents on Software Environment-Fault Troubleshooting},
  author={Zhong, Siqi and Shen, Haiyang and Liu, Mugeng and Pan, Chongyang and Ma, Yun},
  booktitle={NeurIPS 2026 Datasets and Benchmarks Track},
  year={2026}
}
```

## Authors & Contributions

- **Adapter Builder**: MichaelCao0 (`139663530+MichaelCao0@users.noreply.github.com`)
- **Original Benchmark Authors**: Siqi Zhong, Haiyang Shen, Mugeng Liu, Chongyang Pan, Yun Ma (Peking University)
