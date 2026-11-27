"""Custom Harbor agent wrapping the upstream BigFinanceBench ReAct harness.

Use this agent for Scenario 3 parity experiments against
``Rogo-Technologies/big-finance-benchmark``. It runs the unmodified upstream
ReAct loop (``big_finance_harness.agent.run_question``) with the exact upstream
system prompt and four retrieval/calculation tools (``web_search``,
``edgar_search``, ``fetch_url``, ``python_exec``, plus ``final_answer``), then
writes ``/app/output/answer.txt`` and ``/app/output/trace.json`` (serialized
``RunRecord``) so the verifier grades the identical trace format as upstream.

Usage:
    PYTHONPATH="$PWD/src/big-finance-bench/src" harbor run \\
        -p datasets/big-finance-bench \\
        --agent-import-path "big_finance_bench.agent:BigFinanceAgent" \\
        -m "openai/gpt-5.4-mini"
"""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

try:
    from harbor.agents.installed.base import BaseInstalledAgent, with_prompt_template
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext
    _HAS_HARBOR = True
except ImportError:  # pragma: no cover - allows importing helpers without harbor
    _HAS_HARBOR = False
    BaseInstalledAgent = object  # type: ignore[assignment,misc]
    BaseEnvironment = Any  # type: ignore[assignment,misc]
    AgentContext = Any  # type: ignore[assignment,misc]

    def with_prompt_template(fn: Any) -> Any:  # type: ignore[misc]
        return fn

from .adapter import UPSTREAM_COMMIT, UPSTREAM_REPO

_QUERY_RE = re.compile(r"<query>\s*(.*?)\s*</query>", re.DOTALL)

# Environment variables forwarded to the upstream harness inside the container.
_FORWARDED_ENV_VARS = (
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "GEMINI_API_KEY",
    "GEMINI_API_BASE",
    "GOOGLE_GEMINI_BASE_URL",
    "VERCEL_AI_GATEWAY_API_KEY",
    "VERTEXAI_PROJECT",
    "VERTEXAI_LOCATION",
    "VERTEX_ANTHROPIC_LOCATION",
    "VERTEX_DISABLE_DEDICATED",
    "SERP_API_KEY",
    "TAVILY_API_KEY",
    "SEC_EDGAR_USER_AGENT",
    "BFH_ALLOW_INTERNAL_FETCH",
)


def extract_raw_query(instruction: str) -> str:
    """Extract the verbatim upstream query wrapped in <query>...</query>."""
    match = _QUERY_RE.search(instruction)
    if match:
        return match.group(1).strip()
    return instruction.strip()


def normalize_model_id(model_name: str) -> str:
    """Translate Harbor model names (provider/model) to upstream provider:snapshot.

    Already-normalized ``provider:snapshot`` strings (such as
    ``openai:gpt-5.5`` or ``gateway:deepseek/deepseek-v4-pro``) are passed
    through unchanged.
    """
    if ":" in model_name:
        return model_name
    if "/" not in model_name:
        raise ValueError(
            f"Model name must be 'provider/model' or 'provider:snapshot'; got {model_name!r}"
        )
    provider, snapshot = model_name.split("/", 1)
    provider_map = {
        "openai": "openai",
        "anthropic": "anthropic",
        "google": "google",
        "gemini": "google",
        "vertex": "vertex",
        "vertex_ai": "vertex",
        "vertex-anthropic": "vertex-anthropic",
        "gateway": "gateway",
        "vercel_ai_gateway": "gateway",
        "reflection": "reflection",
        "baseten": "baseten",
    }
    mapped = provider_map.get(provider.lower())
    if mapped is None:
        # Fallback: route OpenAI-compatible gateway/custom prefixes via gateway.
        return f"gateway:{model_name}"
    return f"{mapped}:{snapshot}"


class BigFinanceAgent(BaseInstalledAgent):
    """Harbor agent executing the unmodified BigFinanceBench reference harness."""

    def __init__(
        self,
        *args: Any,
        max_steps: int = 50,
        max_output_tokens: int = 65536,
        temperature: float | None = None,
        thinking: str = "off",
        **kwargs: Any,
    ) -> None:
        if not _HAS_HARBOR:
            raise ImportError(
                "harbor is required to instantiate BigFinanceAgent. "
                "Install it with `uv tool install harbor` or `uv sync --extra harbor`."
            )
        super().__init__(*args, **kwargs)
        self._max_steps = max_steps
        self._max_output_tokens = max_output_tokens
        self._temperature = temperature
        self._thinking = thinking

    @staticmethod
    def name() -> str:
        return "big-finance-harness"

    def version(self) -> str | None:
        return self._version or "1.1.0"

    async def install(self, environment: BaseEnvironment) -> None:
        # The task Dockerfile already installs pinned big-finance-harness into
        # /opt/bfb-env. Fall back to installing if a custom image lacks it.
        check = await environment.exec(
            command="test -x /opt/bfb-env/bin/python && /opt/bfb-env/bin/python -c 'import big_finance_harness'",
            user="root",
        )
        if check.return_code != 0:
            await self.exec_as_root(
                environment,
                command=(
                    "python3 -m venv /opt/bfb-env && "
                    f"git clone {shlex.quote(UPSTREAM_REPO)} /tmp/bfb-install && "
                    f"git -C /tmp/bfb-install checkout {shlex.quote(UPSTREAM_COMMIT)} && "
                    "/opt/bfb-env/bin/pip install --no-cache-dir /tmp/bfb-install && "
                    "rm -rf /tmp/bfb-install"
                ),
            )

        runner_src = Path(__file__).parent / "run_big_finance_agent.py"
        staged = self.logs_dir / "run_big_finance_agent.py"
        staged.write_text(runner_src.read_text(encoding="utf-8"), encoding="utf-8")
        await environment.upload_file(
            source_path=staged,
            target_path="/tmp/run_big_finance_agent.py",
        )
        await environment.exec(
            command="chmod +x /tmp/run_big_finance_agent.py",
            user="root",
        )

    def populate_context_post_run(self, context: AgentContext) -> None:
        trace_path = self.logs_dir / "big_finance_trace.json"
        if not trace_path.exists():
            return
        try:
            data = json.loads(trace_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        context.n_input_tokens = data.get("total_prompt_tokens")
        context.n_output_tokens = data.get("total_completion_tokens")
        context.n_cache_tokens = data.get("total_cached_tokens")
        context.cost_usd = data.get("cost_usd")

    @with_prompt_template
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        if not self.model_name:
            raise ValueError("Model name is required for BigFinanceAgent")

        model_id = normalize_model_id(self.model_name)
        raw_query = extract_raw_query(instruction)

        query_file = self.logs_dir / "query.txt"
        query_file.write_text(raw_query, encoding="utf-8")
        await environment.upload_file(
            source_path=query_file,
            target_path="/tmp/bfb_query.txt",
        )

        env = {k: os.environ[k] for k in _FORWARDED_ENV_VARS if os.environ.get(k)}

        cmd_parts = [
            "/opt/bfb-env/bin/python",
            "/tmp/run_big_finance_agent.py",
            "--model",
            shlex.quote(model_id),
            "--query-file",
            "/tmp/bfb_query.txt",
            "--output-dir",
            "/app/output",
            "--trace-log",
            "/logs/agent/big_finance_trace.json",
            "--max-steps",
            str(self._max_steps),
            "--max-output-tokens",
            str(self._max_output_tokens),
            "--thinking",
            shlex.quote(self._thinking),
        ]
        if self._temperature is not None:
            cmd_parts.extend(["--temperature", str(self._temperature)])

        command = " ".join(cmd_parts) + " 2>&1 | tee /logs/agent/big-finance-harness.txt"
        await self.exec_as_agent(environment, command=command, env=env)
