#!/usr/bin/env bash
# Set up a new worktree with dev dependencies.
#
# WADE runs the same locked sync directly through project.setup.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "Setting up worktree in ${ROOT_DIR}..."
echo ""

# Create/ensure virtual environment and install dev dependencies
echo "Installing dev dependencies..."
uv sync --locked --all-extras
echo ""

echo "✓ Worktree setup complete!"
