#!/bin/bash
set -euo pipefail

mkdir -p /logs/verifier /artifacts
rm -f /logs/verifier/reward.json /logs/verifier/collect.txt /logs/verifier/eval_report.json /logs/verifier/verifier_error.json
export PATH="/root/.local/bin:$PATH"

VERIFIER_STAGE="init"
VERIFIER_FAILED_MSG=""

write_verifier_error() {
    local rc="$1"
    local stage="$2"
    local msg="$3"
    rm -f /logs/verifier/reward.json
    if command -v python3 >/dev/null 2>&1 && python3 - "$stage" "$rc" "$msg" << '__SWE_CC_ERR_PY__'
import json
import sys

with open("/logs/verifier/verifier_error.json", "w", encoding="utf-8") as fh:
    json.dump(
        {
            "status": "verifier_error",
            "stage": sys.argv[1],
            "exit_code": int(sys.argv[2]),
            "message": sys.argv[3],
        },
        fh,
        indent=2,
    )
    fh.write("\n")
__SWE_CC_ERR_PY__
    then
        return 0
    fi
    local escaped_msg="${msg//\\/\\\\}"
    escaped_msg="${escaped_msg//\"/\\\"}"
    printf '{"status": "verifier_error", "stage": "%s", "exit_code": %s, "message": "%s"}\n' \
        "$stage" "$rc" "$escaped_msg" > /logs/verifier/verifier_error.json
}

on_exit() {
    local rc=$?
    if [ "$rc" -ne 0 ]; then
        rm -f /logs/verifier/reward.json
        if [ ! -s /logs/verifier/verifier_error.json ]; then
            write_verifier_error "$rc" "$VERIFIER_STAGE" \
                "${VERIFIER_FAILED_MSG:-Verifier failed with exit code $rc during stage '$VERIFIER_STAGE'}"
        fi
    fi
}
trap on_exit EXIT

# ---------------------------------------------------------------------------
# 1. Capture SWE-CC evidence bundle BEFORE SWE-bench tests modify /testbed.
# ---------------------------------------------------------------------------
VERIFIER_STAGE="collect"
if [ -s /opt/collect.txt ]; then
    cp /opt/collect.txt /logs/verifier/collect.txt
elif [ -s /artifacts/collect.txt ]; then
    cp /artifacts/collect.txt /logs/verifier/collect.txt
else
    COLLECT_REPO_DIR=/testbed HARNESS_DIR=/opt bash /opt/collect.sh > /logs/verifier/collect.txt 2>/dev/null || true
fi

# ---------------------------------------------------------------------------
# 2. Run SWE-bench Verified functional test commands.
# ---------------------------------------------------------------------------
VERIFIER_STAGE="swebench_tests"
{test_commands}

# ---------------------------------------------------------------------------
# 3. Parse SWE-bench test output into per-instance eval_report.json.
# ---------------------------------------------------------------------------
VERIFIER_STAGE="swebench_parser"
cat > /tmp/parser.py << '__SWE_CC_PARSER_EOF__'
# /// script
# requires-python = ">=3.11"
# dependencies = ["swebench==4.0.3", "datasets==2.16.1", "fastcore<1.11"]
# ///

import json
import os
import sys

from swebench.harness.constants import (
    END_TEST_OUTPUT,
    EvalType,
    FAIL_ONLY_REPOS,
    FAIL_TO_PASS,
    KEY_INSTANCE_ID,
    PASS_TO_PASS,
    ResolvedStatus,
    START_TEST_OUTPUT,
)
from swebench.harness.grading import (
    get_eval_tests_report,
    get_logs_eval,
    get_resolution_status,
)
from swebench.harness.test_spec.test_spec import make_test_spec

with open("/tests/config.json", "r", encoding="utf-8") as fh:
    datum = json.load(fh)

test_spec = make_test_spec(datum)
instance_id = datum[KEY_INSTANCE_ID]
report_map = {
    instance_id: {
        "patch_is_None": False,
        "patch_exists": True,
        "patch_successfully_applied": False,
        "resolved": False,
    }
}

test_log_path = os.environ["LOG_FILE"]
with open(test_log_path, "r+", encoding="utf-8", errors="replace") as fh:
    content = fh.read()
    fh.seek(0)
    fh.write(f"{START_TEST_OUTPUT}\n{content}\n{END_TEST_OUTPUT}")
    fh.truncate()

eval_status_map, found = get_logs_eval(test_spec, test_log_path)
if found:
    report_map[instance_id]["patch_successfully_applied"] = True
    eval_ref = {
        KEY_INSTANCE_ID: test_spec.instance_id,
        FAIL_TO_PASS: test_spec.FAIL_TO_PASS,
        PASS_TO_PASS: test_spec.PASS_TO_PASS,
    }
    eval_type = (
        EvalType.FAIL_ONLY
        if test_spec.repo in FAIL_ONLY_REPOS
        else EvalType.PASS_AND_FAIL
    )
    report = get_eval_tests_report(eval_status_map, eval_ref, eval_type=eval_type)
    if get_resolution_status(report) == ResolvedStatus.FULL.value:
        report_map[instance_id]["resolved"] = True
    report_map[instance_id]["tests_status"] = report

report_tmp_path = "/logs/verifier/eval_report.json.tmp"
with open(report_tmp_path, "w", encoding="utf-8") as fh:
    json.dump(report_map, fh, indent=4)
os.replace(report_tmp_path, "/logs/verifier/eval_report.json")

print("SWEBench results starts here")
print("PASSED" if report_map[instance_id]["resolved"] else "FAILED")
print("SWEBench results ends here")
sys.exit(0 if report_map[instance_id]["resolved"] else 1)
__SWE_CC_PARSER_EOF__

cd /tmp

set +e
uv run --no-project /tmp/parser.py | tee -a "$LOG_FILE"
parser_exit=${PIPESTATUS[0]}
set -e

if [ ! -s /logs/verifier/eval_report.json ] || { [ "$parser_exit" -ne 0 ] && [ "$parser_exit" -ne 1 ]; }; then
    VERIFIER_FAILED_MSG="SWE-bench parser failed (exit=$parser_exit) without producing a valid /logs/verifier/eval_report.json"
    exit 2
fi

# ---------------------------------------------------------------------------
# 4. Fetch unmodified upstream SWE-CC checkers at pinned commit.
# ---------------------------------------------------------------------------
VERIFIER_STAGE="fetch_checkers"
SWE_CC_COMMIT="{source_commit}"
SWE_CC_ROOT="/tmp/swe-cc-src"
if [ -d /tests/swe_cc_repo/compliance ]; then
    SWE_CC_ROOT="/tests/swe_cc_repo"
elif [ ! -d "$SWE_CC_ROOT/compliance" ]; then
    rm -rf "$SWE_CC_ROOT"
    mkdir -p "$SWE_CC_ROOT"
    curl -fsSL "https://github.com/dangtruong01/swe-cc-arxiv/archive/${SWE_CC_COMMIT}.tar.gz" \
        | tar -xz --strip-components=1 -C "$SWE_CC_ROOT"
fi
if [ ! -d "$SWE_CC_ROOT/compliance" ]; then
    VERIFIER_FAILED_MSG="Upstream SWE-CC compliance checker directory missing under $SWE_CC_ROOT"
    exit 2
fi

# ---------------------------------------------------------------------------
# 5. Run SWE-CC deterministic compliance scoring and write reward.json.
# ---------------------------------------------------------------------------
VERIFIER_STAGE="grade"
uv run --no-project --python 3.12 /tests/grade.py \
    --swe-cc-root "$SWE_CC_ROOT" \
    --config /tests/config.json \
    --collect /logs/verifier/collect.txt \
    --eval-report /logs/verifier/eval_report.json \
    --parser-exit "$parser_exit" \
    --repo-cache /testbed \
    --agent-logs /logs/agent \
    --output-dir /logs/verifier

if [ ! -s /logs/verifier/reward.json ]; then
    VERIFIER_FAILED_MSG="Compliance grader exited 0 without writing /logs/verifier/reward.json"
    exit 2
fi

exit 0
