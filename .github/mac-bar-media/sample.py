"""Write sample quota readings. Temporary: used only to render README media."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

NOW = datetime.now(UTC).replace(microsecond=0)


def at(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def window(name: str, period: str, minutes: int, percent: float, reset: int) -> dict[str, object]:
    return {
        "name": name,
        "period": period,
        "window_minutes": minutes,
        "used_percent": percent,
        "resets_at": at(reset),
        "unlimited": False,
        "pool_id": "main",
        "models": [],
    }


def readings(claude: float) -> list[dict[str, object]]:
    week = 58 + round((claude - 60) / 10)
    tools = [
        ("claude", "Max", [
            window("Current session", "5 hours", 300, claude, 74),
            window("Current week (all models)", "7 days", 10080, week, 3100),
        ]),
        ("codex", "Plus", [
            window("Session", "5 hours", 300, 18, 205),
            window("Week", "7 days", 10080, 34, 5200),
        ]),
        ("copilot", "Pro", [window("premium requests", "monthly", 43200, 47, 20000)]),
        ("grok", "SuperGrok", [window("Week", "7 days", 10080, 22, 2500)]),
    ]
    return [
        {
            "tool": tool,
            "source": "sample",
            "status": "available",
            "observed_at": at(0),
            "plan": plan,
            "windows": windows,
            "paid_usage": [],
        }
        for tool, plan, windows in tools
    ]


if __name__ == "__main__":
    data = readings(float(sys.argv[2]))
    print(json.dumps(data if sys.argv[1] == "usage" else {"fetched_at": at(0), "readings": data}))
