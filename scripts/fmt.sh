#!/usr/bin/env bash
set -euo pipefail

uv run ruff check --fix src/ tests/ scripts/release.py scripts/check_package.py
uv run ruff format src/ tests/ scripts/release.py scripts/check_package.py
