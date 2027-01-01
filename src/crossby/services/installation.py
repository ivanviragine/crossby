"""Static first-install instructions. Never execute installer or sign-in commands."""

from __future__ import annotations


def install_guides(system: str) -> dict[str, dict[str, str]]:
    """One guide for each managed CLI, with commands for the current shell family."""
    windows = system == "Windows"
    unix = system in {"macOS", "Linux", "Linux (WSL)"}

    def guide(
        url: str, login: str, command: str, *, powershell: str | None = None, note: str = ""
    ) -> dict[str, str]:
        selected = powershell if windows and powershell is not None else command
        return {
            "url": url,
            "command": selected if windows or unix else "",
            "login": login,
            "note": note,
        }

    return {
        "codex": guide(
            "https://github.com/openai/codex#installing-and-running-codex-cli",
            "codex login",
            "npm install -g @openai/codex",
            note="Requires npm. The official guide also offers standalone downloads.",
        ),
        "claude": guide(
            "https://code.claude.com/docs/en/quickstart",
            "claude auth login",
            "curl -fsSL https://claude.ai/install.sh | bash",
            powershell="winget install Anthropic.ClaudeCode",
        ),
        "antigravity-cli": guide(
            "https://antigravity.google/docs/getting-started/?tab=cli",
            "agy login",
            "curl -fsSL https://antigravity.google/cli/install.sh | bash",
            powershell="irm https://antigravity.google/cli/install.ps1 | iex",
            note="Use the agy CLI. Check with agy login --status.",
        ),
        "copilot": guide(
            "https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli",
            "copilot login",
            "npm install -g @github/copilot",
            powershell="winget install GitHub.Copilot",
            note="The npm option requires Node.js 22+. GitHub CLI (gh) is separate.",
        ),
        "grok": guide(
            "https://docs.grok.com/build/overview",
            "grok",
            "curl -fsSL https://x.ai/cli/unified/install.sh | bash",
            powershell="irm https://x.ai/cli/unified/install.ps1 | iex",
            note="First launch opens sign-in. This installer can change Cursor aliases.",
        ),
        "cursor": guide(
            "https://docs.grok.com/build/agents-window/cloud-agent/self-hosted/"
            "worker-reference#install-cursor-agent",
            "cursor-agent login (only after confirming a date-based Cursor version)",
            "curl https://cursor.com/install -fsS | bash",
            powershell="",
            note="Legacy Cursor. Check cursor-agent --version first. If it reports Grok, "
            "use the Grok instructions. Do not install both over shared aliases.",
        ),
        "opencode": guide(
            "https://opencode.ai/docs/",
            "opencode auth login",
            "npm install -g @opencode/cli",
            note="Current installer targets v2. CROSSBY verified v1.19.5. Check migration "
            "before changing versions and verify the provider manually.",
        ),
    }
