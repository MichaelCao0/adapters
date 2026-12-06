"""Generate Harbor tasks from EnvFaultBench (NeurIPS 2026 D&B).

Each EnvFaultBench instance represents a reproducible broken software
environment (dependency conflict, misconfiguration, or runtime-state fault)
across Python (186), TypeScript/JavaScript (100), and JVM (62) ecosystems.

Key design points:
- Every generated task builds directly from the upstream instance Dockerfile
  and installs the upstream opaque ``verify`` wrapper (``/.eval/verify.<ext>``
  + ``/usr/local/bin/verify``) so agents have the exact same interactive
  debugging loop as upstream ``pkuaiweb/envfault-bench``.
- Harbor's verifier script (``tests/test.sh``) executes the pristine mounted
  ``/tests/verify.<ext>`` copy (never writable by the agent) so an agent cannot
  cheat by editing ``/.eval/verify.<ext>`` or ``/usr/local/bin/verify``.
- Oracle scripts (``solution/solve.sh``) are synthesized from upstream
  ``fault_pattern.fix_commands`` and persist any ``export VAR=...`` lines into
  ``/etc/profile.d/envfault_env.sh`` so environment-variable fixes carry over
  into the verifier shell.

Dataset source:
- Default: pinned Hugging Face snapshot ``envfaultbench/EnvFaultBench``
  (commit ``36a0400ffed28cc2842ebc8d4979b177374e99b1``), CC BY 4.0.
- Optional: pass ``--data-path`` pointing to a local checkout of the dataset.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import shlex
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HF_REPO_ID = "envfaultbench/EnvFaultBench"
HF_REVISION = "36a0400ffed28cc2842ebc8d4979b177374e99b1"

UPSTREAM_REPO = "https://github.com/pkuaiweb/envfault-bench"
UPSTREAM_COMMIT = "aed2d958fd8afa0599a4836bde1121a1061d1398"

TEMPLATE_DIR = Path(__file__).parent / "task-template"
TASK_PREFIX = "envfault-bench-"
TASK_ORG = "pkuaiweb"

# Deterministic parity subset: 35 of 348 instances (~10%), stratified across
# (ecosystem, difficulty) with a fixed seed.
DEFAULT_PARITY_SIZE = 35
PARITY_SEED = 0


@dataclass(frozen=True)
class EcosystemSpec:
    name: str
    verify_file: str
    verify_ext: str
    eval_exec_cmd: str
    test_exec_cmd: str
    exploration_hints: str
    install_hints: str
    agent_timeout_sec: float
    verifier_timeout_sec: float
    build_timeout_sec: float


ECOSYSTEMS: dict[str, EcosystemSpec] = {
    "python": EcosystemSpec(
        name="python",
        verify_file="verify.py",
        verify_ext="py",
        eval_exec_cmd=(
            'PY_BIN="$(command -v python || command -v python3)"\n'
            'PYTHONPATH="/app:${PYTHONPATH:-}" exec "$PY_BIN" /.eval/verify.py "$@"'
        ),
        test_exec_cmd=(
            'PY_BIN="$(command -v python || command -v python3)"\n'
            'PYTHONPATH="/app:${PYTHONPATH:-}" "$PY_BIN" /tests/verify.py'
        ),
        exploration_hints="pip show <pkg>, python -c 'import <mod>', ls, cat, find",
        install_hints="pip install is fine; do NOT reinstall the OS.",
        agent_timeout_sec=600.0,
        verifier_timeout_sec=180.0,
        build_timeout_sec=600.0,
    ),
    "ts_js": EcosystemSpec(
        name="ts_js",
        verify_file="verify.js",
        verify_ext="js",
        eval_exec_cmd='exec node /.eval/verify.js "$@"',
        test_exec_cmd="node /tests/verify.js",
        exploration_hints='npm ls, node -e "require(\'pkg\')", ls, cat, find',
        install_hints="npm install / npm ci / yarn / pnpm are fine; do NOT reinstall the OS.",
        agent_timeout_sec=600.0,
        verifier_timeout_sec=180.0,
        build_timeout_sec=600.0,
    ),
    "jvm": EcosystemSpec(
        name="jvm",
        verify_file="verify.sh",
        verify_ext="sh",
        eval_exec_cmd='exec bash /.eval/verify.sh "$@"',
        test_exec_cmd="bash /tests/verify.sh",
        exploration_hints="mvn --version, gradle --version, ls, find, cat",
        install_hints="mvn install / gradle build / mvn clean compile are fine; do NOT reinstall the OS.",
        agent_timeout_sec=900.0,
        verifier_timeout_sec=240.0,
        build_timeout_sec=900.0,
    ),
}

_VERIFY_CMD_LINE_RE = re.compile(
    r"^\s*(?:CMD|ENTRYPOINT)\s+.*verify\.(?:py|js|sh)",
    re.IGNORECASE,
)


def resolve_dataset_root(data_path: Path | None = None) -> Path:
    """Return local path to the EnvFaultBench dataset (downloading from HF if needed)."""
    if data_path is not None:
        root = Path(data_path)
        if not (root / "data" / "instances.jsonl").is_file():
            raise FileNotFoundError(
                f"Expected data/instances.jsonl under {root}"
            )
        return root

    from huggingface_hub import snapshot_download

    local_dir = snapshot_download(
        repo_id=HF_REPO_ID,
        repo_type="dataset",
        revision=HF_REVISION,
    )
    return Path(local_dir)


def load_instances(dataset_root: Path) -> list[dict[str, Any]]:
    """Load all instance metadata records from data/instances.jsonl."""
    jsonl_path = dataset_root / "data" / "instances.jsonl"
    items: list[dict[str, Any]] = []
    with open(jsonl_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def sanitize_id(raw_id: str) -> str:
    """Convert an upstream instance_id into a stable, registry-safe slug."""
    safe = re.sub(r"[^a-z0-9-]+", "-", str(raw_id).lower()).strip("-")
    if not safe:
        raise ValueError(f"Could not derive valid task slug from {raw_id!r}")
    return safe


def task_dir_name_for(instance_id: str) -> str:
    return f"{TASK_PREFIX}{sanitize_id(instance_id)}"


def registry_task_name_for(instance_id: str) -> str:
    return f"{TASK_ORG}/envfault-bench__{sanitize_id(instance_id)}"


def map_difficulty(raw_difficulty: Any) -> str:
    try:
        level = int(raw_difficulty)
    except (TypeError, ValueError):
        return "medium"
    if level <= 1:
        return "easy"
    if level == 2:
        return "medium"
    return "hard"


def parity_subset(
    items: list[dict[str, Any]],
    parity_size: int = DEFAULT_PARITY_SIZE,
    seed: int = PARITY_SEED,
) -> list[dict[str, Any]]:
    """Deterministically sample parity_size instances stratified by (ecosystem, difficulty)."""
    ordered = sorted(items, key=lambda x: str(x["instance_id"]))
    n = len(ordered)
    if parity_size >= n:
        return ordered

    strata: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for it in ordered:
        key = (str(it.get("ecosystem", "")), map_difficulty(it.get("difficulty")))
        strata.setdefault(key, []).append(it)

    quota = {k: parity_size * len(v) / n for k, v in strata.items()}
    counts = {k: math.floor(q) for k, q in quota.items()}
    remainder = parity_size - sum(counts.values())
    for k in sorted(quota, key=lambda key: (counts[key] - quota[key], key))[:remainder]:
        counts[k] += 1

    rng = random.Random(seed)
    selected: list[dict[str, Any]] = []
    for k in sorted(strata):
        if counts[k] > 0:
            selected.extend(rng.sample(strata[k], counts[k]))
    return sorted(selected, key=lambda x: str(x["instance_id"]))


def _extract_workdir(upstream_dockerfile: str) -> str:
    """Return the final WORKDIR declared in the upstream Dockerfile (default /app)."""
    wds = re.findall(r"^\s*WORKDIR\s+(.+?)\s*$", upstream_dockerfile, re.MULTILINE)
    return wds[-1].strip() if wds else "/app"


def _detect_verify_subdir(verify_content: str) -> str | None:
    """Detect an explicit `cd /app/<subdir>` target used by verify scripts."""
    match = re.search(r"^\s*cd\s+(/(?:app|workspace)/\S+)", verify_content, re.MULTILINE)
    return match.group(1).strip().rstrip(";") if match else None


def render_dockerfile(upstream_dockerfile: str, eco: EcosystemSpec) -> str:
    """Append opaque /usr/local/bin/verify wrapper onto the upstream Dockerfile.

    Strips trailing verify-running CMD lines so Harbor can keep the container
    alive cleanly across Docker and Daytona backends.
    """
    cleaned_lines = [
        ln
        for ln in upstream_dockerfile.rstrip().splitlines()
        if not _VERIFY_CMD_LINE_RE.match(ln)
    ]
    workdir = _extract_workdir(upstream_dockerfile)
    wrapper_lines = [
        "#!/bin/sh",
        "[ -f /etc/profile.d/envfault_env.sh ] && . /etc/profile.d/envfault_env.sh",
        f"cd {shlex.quote(workdir)} 2>/dev/null || true",
        *eco.eval_exec_cmd.splitlines(),
    ]
    wrapper_args = " ".join(shlex.quote(line) for line in wrapper_lines)

    suffix = [
        "",
        "# --- Harbor EnvFaultBench runtime setup ---",
        f"COPY .eval_verify.{eco.verify_ext} /.eval/verify.{eco.verify_ext}",
        (
            f"RUN chmod +x /.eval/verify.{eco.verify_ext} "
            f"&& mkdir -p /app /usr/local/bin /etc/profile.d "
            f"&& printf '%s\\n' {wrapper_args} > /usr/local/bin/verify "
            f"&& chmod +x /usr/local/bin/verify "
            f"&& rm -f /app/fix.sh /fix.sh /app/verify.py /verify.py /app/verify.pyc "
            f"/app/verify.js /verify.js /app/verify.sh /verify.sh"
        ),
        'CMD ["/bin/sh"]',
        "",
    ]
    return "\n".join(cleaned_lines + suffix)


def _normalize_fix_command(raw_cmd: str) -> str:
    """Normalize upstream fix_commands entries into valid bash.

    Handles two upstream dataset quirks:
    - Literal ``\\n`` escapes embedded inside heredoc commands (e.g. ``fastify_fastify_431``).
    - Non-executable host-level placeholder commands containing ``<image_name>``
      (e.g. ``rq_rq_1041``), which are commented out cleanly so ``solve.sh``
      remains syntactically valid.
    """
    cmd = str(raw_cmd).strip()
    if not cmd:
        return ""
    if "<<" in cmd and "\\n" in cmd:
        cmd = cmd.replace("\\n", "\n")
    if "<image_name>" in cmd or "<command>" in cmd:
        return (
            f"# Upstream host-level placeholder command (not runnable in-container): {cmd}\n"
            'echo "Note: upstream fix_command is a host-level container flag; skipping."'
        )
    return cmd


def render_solve_script(
    fix_commands: list[str],
    *,
    workdir: str = "/app",
    verify_content: str = "",
) -> str:
    """Generate solution/solve.sh from upstream fault_pattern.fix_commands.

    Persists any ``export VAR=...`` lines into ``/etc/profile.d/envfault_env.sh``
    and ``/root/.bashrc``, includes local ``node_modules/.bin`` on PATH, preserves
    the Dockerfile WORKDIR (or verify script project subdir), and bridges any
    ``/tmp/<project>`` paths relocated to ``/app/<project>`` during image builds.
    """
    normalized = [c for raw in fix_commands if (c := _normalize_fix_command(raw))]
    joined = "\n".join(normalized)
    verify_subdir = _detect_verify_subdir(verify_content)

    lines = [
        "#!/bin/bash",
        "set -euo pipefail",
        "",
        "mkdir -p /etc/profile.d",
        'export PATH="/app/node_modules/.bin:./node_modules/.bin:$PATH"',
        f"cd {shlex.quote(workdir)} 2>/dev/null || true",
    ]
    if verify_subdir and verify_subdir not in joined:
        q_sub = shlex.quote(verify_subdir)
        lines.append(f"[ -d {q_sub} ] && cd {q_sub}")

    # Bridge /tmp/<name> paths when upstream relocated the project to /app/<name>.
    tmp_refs = sorted(set(re.findall(r"/tmp/([A-Za-z0-9._-]+)", joined)))
    for name in tmp_refs:
        q_app = shlex.quote(f"/app/{name}")
        q_tmp = shlex.quote(f"/tmp/{name}")
        lines.append(
            f"[ -d {q_app} ] && [ ! -e {q_tmp} ] && ln -sfn {q_app} {q_tmp} || true"
        )

    lines.append("")
    for cmd in normalized:
        lines.append(cmd)
        if "\n" not in cmd and re.match(r"^export\s+[A-Za-z_][A-Za-z0-9_]*=", cmd):
            quoted = shlex.quote(cmd)
            lines.append(f"printf '%s\\n' {quoted} >> /etc/profile.d/envfault_env.sh")
            lines.append(f"printf '%s\\n' {quoted} >> /root/.bashrc")
    lines.append("")
    return "\n".join(lines)


def _chmod_executable(path: Path) -> None:
    if path.is_file():
        mode = path.stat().st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class EnvFaultBenchAdapter:
    """Convert EnvFaultBench instances into Harbor task directories."""

    def __init__(
        self,
        output_dir: Path,
        *,
        limit: int | None = None,
        overwrite: bool = False,
        task_ids: list[str] | None = None,
        data_path: Path | None = None,
        split: str = "full",
        ecosystems: list[str] | None = None,
        parity_size: int = DEFAULT_PARITY_SIZE,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.limit = limit
        self.overwrite = overwrite
        self.task_ids = task_ids
        self.data_path = Path(data_path) if data_path else None
        self.split = split
        self.ecosystems = [e.lower() for e in ecosystems] if ecosystems else None
        self.parity_size = parity_size

    def _select_items(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        selected = sorted(items, key=lambda x: str(x["instance_id"]))
        if self.ecosystems:
            allowed = set(self.ecosystems)
            selected = [
                it for it in selected if str(it.get("ecosystem", "")).lower() in allowed
            ]
        if self.split == "verified":
            selected = [it for it in selected if it.get("fix_verified") is True]
        elif self.split == "parity":
            selected = parity_subset(selected, parity_size=self.parity_size)

        if self.task_ids:
            wanted = set(self.task_ids)
            selected = [
                it
                for it in selected
                if str(it["instance_id"]) in wanted
                or sanitize_id(it["instance_id"]) in wanted
                or task_dir_name_for(it["instance_id"]) in wanted
            ]
            known = (
                {str(it["instance_id"]) for it in selected}
                | {sanitize_id(it["instance_id"]) for it in selected}
                | {task_dir_name_for(it["instance_id"]) for it in selected}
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
        dataset_root = resolve_dataset_root(self.data_path)
        items = self._select_items(load_instances(dataset_root))
        self.output_dir.mkdir(parents=True, exist_ok=True)

        written: list[Path] = []
        skipped = 0
        for item in items:
            task_dir = self.output_dir / task_dir_name_for(item["instance_id"])
            if task_dir.exists():
                if not self.overwrite:
                    skipped += 1
                    continue
                shutil.rmtree(task_dir)
            self._write_task(task_dir, item, dataset_root)
            written.append(task_dir)

        print(
            f"Wrote {len(written)} task(s) to {self.output_dir}"
            + (f" (skipped {skipped} existing; use --overwrite)" if skipped else "")
        )
        return written

    def _write_task(
        self,
        task_dir: Path,
        item: dict[str, Any],
        dataset_root: Path,
    ) -> None:
        shutil.copytree(TEMPLATE_DIR, task_dir)

        instance_id = str(item["instance_id"])
        eco_key = str(item["ecosystem"]).lower()
        if eco_key not in ECOSYSTEMS:
            raise ValueError(f"Unsupported ecosystem {eco_key!r} for {instance_id}")
        eco = ECOSYSTEMS[eco_key]

        inst_dir = dataset_root / item["instance_path"]
        upstream_dockerfile = (inst_dir / "Dockerfile").read_text(encoding="utf-8")
        verify_src = inst_dir / eco.verify_file
        if not verify_src.is_file():
            raise FileNotFoundError(f"Missing {eco.verify_file} in {inst_dir}")
        verify_content = verify_src.read_text(encoding="utf-8")

        # 1. task.toml
        fault_type = str(item.get("fault_type") or "environment_fault")
        fault_layer = str(item.get("fault_layer") or "runtime")
        fix_strategy = str(item.get("fix_strategy") or "unknown")
        difficulty_label = map_difficulty(item.get("difficulty"))
        toml_path = task_dir / "task.toml"
        toml_text = (
            toml_path.read_text(encoding="utf-8")
            .replace("{registry_task_name}", registry_task_name_for(instance_id))
            .replace("{instance_id}", instance_id)
            .replace("{ecosystem}", eco.name)
            .replace("{difficulty}", difficulty_label)
            .replace("{upstream_difficulty}", str(item.get("difficulty", 2)))
            .replace("{fault_type}", fault_type)
            .replace("{fault_layer}", fault_layer)
            .replace("{fix_strategy}", fix_strategy)
            .replace("{fix_verified}", "true" if item.get("fix_verified") is True else "false")
            .replace("{agent_timeout_sec}", f"{eco.agent_timeout_sec}")
            .replace("{verifier_timeout_sec}", f"{eco.verifier_timeout_sec}")
            .replace("{build_timeout_sec}", f"{eco.build_timeout_sec}")
        )
        toml_path.write_text(toml_text, encoding="utf-8")

        # 2. instruction.md (matches upstream claude_code.py / codex_cli.py prompt)
        instr_path = task_dir / "instruction.md"
        instr_text = (
            instr_path.read_text(encoding="utf-8")
            .replace("{ecosystem}", eco.name)
            .replace("{dockerfile}", upstream_dockerfile[:3000].strip())
            .replace("{exploration_hints}", eco.exploration_hints)
            .replace("{install_hints}", eco.install_hints)
        )
        instr_path.write_text(instr_text, encoding="utf-8")

        # 3. environment/Dockerfile + opaque .eval_verify.<ext>
        env_dir = task_dir / "environment"
        (env_dir / f".eval_verify.{eco.verify_ext}").write_text(
            verify_content, encoding="utf-8"
        )
        (env_dir / "Dockerfile").write_text(
            render_dockerfile(upstream_dockerfile, eco), encoding="utf-8"
        )

        # 4. solution/solve.sh
        workdir = _extract_workdir(upstream_dockerfile)
        fix_commands = list((item.get("fault_pattern") or {}).get("fix_commands") or [])
        solve_path = task_dir / "solution" / "solve.sh"
        solve_path.write_text(
            render_solve_script(
                fix_commands, workdir=workdir, verify_content=verify_content
            ),
            encoding="utf-8",
        )
        _chmod_executable(solve_path)

        # 5. tests/verify.<ext> + tests/test.sh (runs pristine mounted /tests/verify.<ext>)
        tests_dir = task_dir / "tests"
        pristine_verify = tests_dir / eco.verify_file
        pristine_verify.write_text(verify_content, encoding="utf-8")
        _chmod_executable(pristine_verify)

        # Copy optional regression_tests.json if present in the upstream instance.
        reg_src = inst_dir / "regression_tests.json"
        if reg_src.is_file():
            shutil.copy2(reg_src, tests_dir / "regression_tests.json")

        test_sh_path = tests_dir / "test.sh"
        test_sh_text = (
            test_sh_path.read_text(encoding="utf-8")
            .replace("{workdir}", shlex.quote(workdir))
            .replace("{verify_exec_cmd}", eco.test_exec_cmd)
            .replace("{verify_file}", eco.verify_file)
        )
        test_sh_path.write_text(test_sh_text, encoding="utf-8")
        _chmod_executable(test_sh_path)
