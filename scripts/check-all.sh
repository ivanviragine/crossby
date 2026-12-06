#!/usr/bin/env bash
set -euo pipefail

uv run --frozen --no-sync python scripts/release.py check

echo "=== Tests ==="
./scripts/test.sh

echo ""
echo "=== Lint + Types ==="
./scripts/check.sh
