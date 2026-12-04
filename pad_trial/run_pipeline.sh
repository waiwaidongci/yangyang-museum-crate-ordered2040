#!/usr/bin/env bash
# One-command reproducible pipeline for the C42 pad-allocation trial.
# Uses the prepared Python 3.11 venv with numpy/scipy/scikit-learn.
set -euo pipefail
PY="${PYTHON:-/opt/solo2611/python/bin/python3}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
"$PY" -I "$DIR/01_explore.py" >/dev/null
"$PY" -I "$DIR/02_build_ledger.py" >/dev/null
"$PY" -I "$DIR/03_analyze.py" >/dev/null
"$PY" -I "$DIR/05_split_sensitivity.py" >/dev/null
"$PY" -I "$DIR/04_independent_check.py"
echo "Pipeline complete. Report: $DIR/out/换法结论与依据.md"
