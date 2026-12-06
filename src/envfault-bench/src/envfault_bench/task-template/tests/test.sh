#!/bin/bash
set -uo pipefail

# Execute the pristine mounted verification script (/tests/{verify_file})
# directly so agents cannot tamper with /.eval/ or /usr/local/bin/verify.
# Writes reward to /logs/verifier/reward.txt and /logs/verifier/reward.json.
mkdir -p /logs/verifier

# Load any environment-variable fixes persisted by the agent or oracle.
if [ -f /etc/profile.d/envfault_env.sh ]; then
    # shellcheck disable=SC1091
    . /etc/profile.d/envfault_env.sh
fi
if [ -f /etc/environment ]; then
    set -a
    # shellcheck disable=SC1091
    . /etc/environment 2>/dev/null || true
    set +a
fi

cd {workdir} 2>/dev/null || true

set +e
{verify_exec_cmd}
VERIFY_RC=$?
set -e

if [ "${VERIFY_RC}" -eq 0 ]; then
    echo 1 > /logs/verifier/reward.txt
    printf '{"reward": 1.0, "resolved": 1.0}\n' > /logs/verifier/reward.json
    echo "EnvFaultBench verification PASSED (exit 0)."
else
    echo 0 > /logs/verifier/reward.txt
    printf '{"reward": 0.0, "resolved": 0.0}\n' > /logs/verifier/reward.json
    echo "EnvFaultBench verification FAILED (exit ${VERIFY_RC})."
fi

exit "${VERIFY_RC}"
