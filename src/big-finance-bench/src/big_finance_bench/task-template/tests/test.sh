#!/bin/bash
set -euo pipefail

# Grade /app/output/ against this item's reference answer and point-weighted
# rubric using the unmodified upstream BigFinanceBench grader.
# grade.py writes numeric metrics to /logs/verifier/reward.json.
mkdir -p /logs/verifier

# Map GOOGLE_GEMINI_BASE_URL -> GEMINI_API_BASE when only the former is set.
if [ -z "${GEMINI_API_BASE:-}" ] && [ -n "${GOOGLE_GEMINI_BASE_URL:-}" ]; then
    export GEMINI_API_BASE="${GOOGLE_GEMINI_BASE_URL}"
fi

# Drop empty env vars so LiteLLM / provider SDKs never treat "" as a real key or URL.
for var in \
    OPENAI_API_KEY \
    ANTHROPIC_API_KEY \
    GEMINI_API_KEY \
    VERCEL_AI_GATEWAY_API_KEY \
    OPENAI_BASE_URL \
    ANTHROPIC_BASE_URL \
    GEMINI_API_BASE \
    GOOGLE_GEMINI_BASE_URL \
    VERTEXAI_PROJECT \
    VERTEXAI_LOCATION \
    VERTEX_ANTHROPIC_LOCATION \
    VERTEX_DISABLE_DEDICATED \
    BFB_JUDGE_MODELS
do
    [ -z "${!var:-}" ] && unset "$var"
done

/opt/bfb-env/bin/python /tests/grade.py
