#!/usr/bin/env bash
set -euo pipefail

# Avoid launching the macOS developer-tools shim for every Git call.
if [[ $OSTYPE == darwin* && $(command -v git) == /usr/bin/git ]]; then
    git_core=$(git --exec-path)
    if [[ -x "$git_core/git" ]]; then
        export PATH="$git_core:$PATH"
    fi
fi

# Keep focused runs serial for quick startup and debugging.
if [[ $# == 0 || ${1:-} == --fast ]]; then
    if [[ ${1:-} == --fast ]]; then
        shift
        echo "Fast run skips worktree launches, nested Codex terminals, and Claude/Copilot SDK suites."
        set -- \
            --ignore=tests/unit/test_scenes/test_worktree_launch.py \
            --ignore=tests/integration/test_codex_terminal.py \
            --ignore=tests/unit/test_ai_tools/test_claude_sdk.py \
            --ignore=tests/unit/test_ai_tools/test_copilot_sdk.py \
            "$@"
    fi
    set -- -n auto --maxprocesses=4 --dist=worksteal -q "$@"
fi

exec uv run --extra dev pytest "$@"
