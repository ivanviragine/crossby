#!/usr/bin/env bash
set -euo pipefail
release_scripts=(scripts/release.py scripts/check_package.py scripts/ci_reuse.py)

uv run ruff check --fix src/ tests/ "${release_scripts[@]}"
uv run ruff format src/ tests/ "${release_scripts[@]}"
