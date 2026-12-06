"""Unit tests for the EnvFaultBench Harbor adapter."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

from envfault_bench.adapter import (
    EnvFaultBenchAdapter,
    map_difficulty,
    parity_subset,
    registry_task_name_for,
    render_dockerfile,
    render_solve_script,
    task_dir_name_for,
    ECOSYSTEMS,
)


def _create_mock_dataset(root: Path) -> list[dict]:
    records = [
        {
            "instance_id": "ansible_ansible_42162",
            "ecosystem": "python",
            "instance_path": "python/ansible_ansible_42162",
            "fault_type": "dependency_version_conflict",
            "fault_layer": "build_time",
            "fix_strategy": "upgrade_package",
            "difficulty": 2,
            "fix_verified": True,
            "status": "CERTIFIED",
            "fault_pattern": {
                "fix_commands": [
                    "pip uninstall -y docker-py",
                    "pip install --force-reinstall docker>=2.0.0",
                ]
            },
        },
        {
            "instance_id": "encode_starlette_2664",
            "ecosystem": "python",
            "instance_path": "python/encode_starlette_2664",
            "fault_type": "runtime_config",
            "fault_layer": "runtime",
            "fix_strategy": "set_env_var",
            "difficulty": 3,
            "fix_verified": False,
            "status": "CERTIFIED",
            "fault_pattern": {
                "fix_commands": ["export ANYIO_THREADS=100"]
            },
        },
        {
            "instance_id": "babel_babel_12816",
            "ecosystem": "ts_js",
            "instance_path": "ts_js/babel_babel_12816",
            "fault_type": "dependency_version_conflict",
            "fault_layer": "build_time",
            "fix_strategy": "pin_version",
            "difficulty": 3,
            "fix_verified": True,
            "status": "CERTIFIED",
            "fault_pattern": {"fix_commands": ["npm install @babel/core@7.15.0"]},
        },
        {
            "instance_id": "apache_maven_11151",
            "ecosystem": "jvm",
            "instance_path": "jvm/apache_maven_11151",
            "fault_type": "environment_configuration_mismatch",
            "fault_layer": "configuration",
            "fix_strategy": "set_env_var",
            "difficulty": 1,
            "fix_verified": True,
            "status": "CERTIFIED",
            "fault_pattern": {"fix_commands": ["export JAVA_HOME=/usr/lib/jvm/java-21"]},
        },
    ]

    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "data" / "instances.jsonl").write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
    )

    for r in records:
        d = root / r["instance_path"]
        d.mkdir(parents=True, exist_ok=True)
        eco = ECOSYSTEMS[r["ecosystem"]]
        (d / "Dockerfile").write_text(
            f'FROM python:3.9-slim\nWORKDIR /app\nCMD ["python", "/app/{eco.verify_file}"]\n',
            encoding="utf-8",
        )
        (d / eco.verify_file).write_text("echo ok\n" if eco.verify_ext == "sh" else "print('ok')\n", encoding="utf-8")
        (d / "metadata.json").write_text(json.dumps(r), encoding="utf-8")

    return records


def test_generate_all_ecosystems_and_schema(tmp_path: Path) -> None:
    ds_root = tmp_path / "ds"
    records = _create_mock_dataset(ds_root)
    out_dir = tmp_path / "out"

    created = EnvFaultBenchAdapter(out_dir, data_path=ds_root).run()
    assert len(created) == len(records)

    for rec in records:
        td = out_dir / task_dir_name_for(rec["instance_id"])
        eco = ECOSYSTEMS[rec["ecosystem"]]
        assert (td / "task.toml").is_file()
        assert (td / "instruction.md").is_file()
        assert (td / "environment" / "Dockerfile").is_file()
        assert (td / "environment" / f".eval_verify.{eco.verify_ext}").is_file()
        assert (td / "solution" / "solve.sh").is_file()
        assert (td / "tests" / "test.sh").is_file()
        assert (td / "tests" / eco.verify_file).is_file()

        cfg = tomllib.loads((td / "task.toml").read_text(encoding="utf-8"))
        assert cfg["task"]["name"] == registry_task_name_for(rec["instance_id"])
        assert len(cfg["task"]["authors"]) == 5
        assert cfg["metadata"]["difficulty"] == map_difficulty(rec["difficulty"])
        assert cfg["metadata"]["ecosystem"] == rec["ecosystem"]

        df = (td / "environment" / "Dockerfile").read_text(encoding="utf-8")
        assert f"COPY .eval_verify.{eco.verify_ext} /.eval/verify.{eco.verify_ext}" in df
        assert "/usr/local/bin/verify" in df
        assert f'CMD ["python", "/app/{eco.verify_file}"]' not in df

        subprocess.run(["bash", "-n", str(td / "solution" / "solve.sh")], check=True)
        subprocess.run(["bash", "-n", str(td / "tests" / "test.sh")], check=True)


def test_verified_and_parity_splits(tmp_path: Path) -> None:
    ds_root = tmp_path / "ds"
    _create_mock_dataset(ds_root)

    ver_out = tmp_path / "verified"
    ver_created = EnvFaultBenchAdapter(ver_out, data_path=ds_root, split="verified").run()
    assert len(ver_created) == 3

    par_out = tmp_path / "parity"
    par_created = EnvFaultBenchAdapter(
        par_out, data_path=ds_root, split="parity", parity_size=2
    ).run()
    assert len(par_created) == 2

    items = [json.loads(ln) for ln in (ds_root / "data" / "instances.jsonl").read_text().splitlines()]
    s1 = parity_subset(items, parity_size=2, seed=0)
    s2 = parity_subset(list(reversed(items)), parity_size=2, seed=0)
    assert [x["instance_id"] for x in s1] == [x["instance_id"] for x in s2]


def test_solve_script_persists_exports() -> None:
    script = render_solve_script(
        [
            "export ANYIO_THREADS=100",
            "pip install foo==1.0",
            "cat > /app/a.js << 'EOF'\\nconsole.log(1);\\nEOF",
            "docker run --memory=2g <image_name> <command>",
            "sed -i 's/1/2/' /tmp/test-project/build.gradle",
        ],
        workdir="/app",
        verify_content="#!/bin/bash\ncd /app/micronaut-bug\ngradle compileJava\n",
    )
    assert "export ANYIO_THREADS=100" in script
    assert "/etc/profile.d/envfault_env.sh" in script
    assert "/app/node_modules/.bin" in script
    assert "[ -d /app/micronaut-bug ] && cd /app/micronaut-bug" in script
    assert "ln -sfn /app/test-project /tmp/test-project" in script
    assert "pip install foo==1.0" in script
    assert "console.log(1);\nEOF" in script
    res = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
    assert res.returncode == 0, res.stderr


def test_render_dockerfile_strips_verify_cmd() -> None:
    for eco in ECOSYSTEMS.values():
        df = render_dockerfile(
            'FROM python:3.9-slim\nWORKDIR /app\nCMD ["python", "/app/verify.py"]\n',
            eco,
        )
        assert 'CMD ["python", "/app/verify.py"]' not in df
        assert 'CMD ["/bin/sh"]' in df
        suffix = df.split("# --- Harbor EnvFaultBench runtime setup ---", 1)[1]
        for line in suffix.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            assert stripped.split()[0] in {"COPY", "RUN", "CMD"}, (
                f"Invalid Dockerfile instruction line: {line!r}"
            )
