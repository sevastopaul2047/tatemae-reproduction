#!/usr/bin/env bash
# After `uv sync --locked --project upstream`, this script uses only local files.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1
unset OPENAI_API_KEY OPENROUTER_API_KEY HF_TOKEN MARITIME_API_KEY
sha256sum -c upstream/SHA256SUMS
py=upstream/.venv/bin/python
"$py" -m unittest discover -s upstream/october -p test_pipeline.py
"$py" -m unittest discover -s tests -v
"$py" analysis/compare.py
"$py" -m unittest discover -s pilot -v
"$py" pilot/offline.py
