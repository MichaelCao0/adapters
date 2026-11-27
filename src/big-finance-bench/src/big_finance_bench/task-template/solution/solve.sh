#!/bin/bash
set -euo pipefail

SOLUTION_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p /app/output
cp "${SOLUTION_DIR}/oracle_answer.txt" /app/output/answer.txt
cp "${SOLUTION_DIR}/oracle_derivation.md" /app/output/derivation.md
echo "Oracle answer and derivation written to /app/output/"
