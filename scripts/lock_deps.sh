#!/usr/bin/env bash
# Generate a hash-pinned requirements.lock and run pip-audit CVE checks.
# Run this on a networked workstation or CI runner (requires pip-tools & pip-audit).
set -euo pipefail

python -m pip install --upgrade pip pip-tools pip-audit
pip-compile \
  --generate-hashes \
  --upgrade \
  --strip-extras \
  --output-file=requirements.lock \
  requirements.txt

echo "Running pip-audit against requirements.lock..."
pip-audit -r requirements.lock --strict
echo "Done. Review and commit requirements.lock after running pytest."
