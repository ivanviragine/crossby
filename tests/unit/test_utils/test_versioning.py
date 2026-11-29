"""Generic version probe helpers moved from ``scenes/versioning.py``.

Patches target the **new** home (``crossby.utils.versioning``) — the module the
probe now lives in and where ``shutil`` / ``subprocess`` are imported.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from crossby.utils import versioning


class TestParseSemver:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("2.1.218 (Claude Code)", (2, 1, 218)),
            ("codex-cli 0.146.0", (0, 146, 0)),
            ("GitHub Copilot CLI 1.0.77.", (1, 0, 77)),
            ("1.1.10", (1, 1, 10)),
            ("v2.1", (2, 1, 0)),
            ("no version here", None),
        ],
    )
    def test_parse(self, text: str, expected: tuple[int, int, int] | None) -> None:
        assert versioning.parse_semver(text) == expected


class TestDetectBinaryVersion:
    def test_missing_binary_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: None)
        assert versioning.detect_binary_version("nope") is None

    def test_parses_stdout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/usr/bin/claude")

        def fake_run(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout="2.1.218 (Claude Code)\n", stderr=""
            )

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)
        assert versioning.detect_binary_version("claude") == (2, 1, 218)

    def test_info_preserves_exact_version_line_and_normalized_tuple(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/usr/bin/agent")

        def fake_run(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="Cursor Agent 2026.09.02-c22c1a3\nmore output\n",
                stderr="",
            )

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)
        detected = versioning.detect_binary_version_info("agent")
        assert detected is not None
        assert detected.normalized == (2026, 9, 2)
        assert detected.text == "Cursor Agent 2026.09.02-c22c1a3"
        assert detected.raw == detected.text

    def test_caller_can_shorten_probe_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/usr/bin/agent")
        observed: list[float] = []

        def fake_run(*_a: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            observed.append(float(kwargs["timeout"]))
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="v1.2.3", stderr="")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)

        assert versioning.detect_binary_version_info("agent", timeout_seconds=0.25) is not None
        assert observed == [0.25]

    def test_falls_back_to_stderr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/x")

        def fake_run(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="v0.9.1")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)
        assert versioning.detect_binary_version("x") == (0, 9, 1)

    def test_nonzero_exit_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A failed --version whose error output still carries a version-shaped
        # string must read as unknown, not sneak past a feature/version gate.
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/x")

        def fake_run(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=[], returncode=1, stdout="", stderr="error: unknown flag near v9.9.9"
            )

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)
        assert versioning.detect_binary_version("x") is None

    def test_timeout_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/x")

        def boom(*_a: object, **_k: object) -> object:
            raise subprocess.TimeoutExpired(cmd="x", timeout=5)

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", boom)
        assert versioning.detect_binary_version("x") is None

    def test_oserror_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A raw OSError from exec (permission denied / not executable) is caught.
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/x")

        def boom(*_a: object, **_k: object) -> object:
            raise OSError("permission denied")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", boom)
        assert versioning.detect_binary_version("x") is None

    def test_output_decode_error_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/x")

        def boom(*_a: object, **_k: object) -> object:
            raise UnicodeDecodeError("ascii", b"\xff", 0, 1, "ordinal not in range")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", boom)
        assert versioning.detect_binary_version_info("x") is None

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX process-group contract")
    def test_successful_probe_kills_detached_helper(self, tmp_path: Path) -> None:
        marker = tmp_path / "helper-survived"
        probe = tmp_path / "version-probe"
        child_code = (
            "import pathlib,time; "
            "time.sleep(0.5); "
            f"pathlib.Path({str(marker)!r}).write_text('alive', encoding='utf-8')"
        )
        probe.write_text(
            "\n".join(
                [
                    f"#!{sys.executable}",
                    "import subprocess, sys",
                    "subprocess.Popen(",
                    f"    [sys.executable, '-c', {child_code!r}],",
                    "    stdin=subprocess.DEVNULL,",
                    "    stdout=subprocess.DEVNULL,",
                    "    stderr=subprocess.DEVNULL,",
                    ")",
                    "print('probe 1.2.3')",
                ]
            ),
            encoding="utf-8",
        )
        probe.chmod(0o755)

        assert versioning.detect_binary_version(str(probe)) == (1, 2, 3)
        time.sleep(0.8)
        assert not marker.exists()

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX process-group contract")
    def test_timed_out_probe_kills_detached_helper(self, tmp_path: Path) -> None:
        marker = tmp_path / "timeout-helper-survived"
        probe = tmp_path / "slow-version-probe"
        child_code = (
            "import pathlib,time; "
            "time.sleep(0.5); "
            f"pathlib.Path({str(marker)!r}).write_text('alive', encoding='utf-8')"
        )
        probe.write_text(
            "\n".join(
                [
                    f"#!{sys.executable}",
                    "import subprocess, sys, time",
                    "subprocess.Popen(",
                    f"    [sys.executable, '-c', {child_code!r}],",
                    "    stdin=subprocess.DEVNULL,",
                    "    stdout=subprocess.DEVNULL,",
                    "    stderr=subprocess.DEVNULL,",
                    ")",
                    "print('probe 1.2.3', flush=True)",
                    "time.sleep(30)",
                ]
            ),
            encoding="utf-8",
        )
        probe.chmod(0o755)

        assert versioning.detect_binary_version_info(str(probe), timeout_seconds=0.1) is None
        time.sleep(0.8)
        assert not marker.exists()


class TestProbeBinaryVersion:
    """``probe_binary_version`` says why a probe found no version."""

    @staticmethod
    def _installed(monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: "/x")

    def test_found(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._installed(monkeypatch)

        def fake_run(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="v1.2.3", stderr="")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)
        probe = versioning.probe_binary_version("x")
        assert probe.status is versioning.VersionProbeStatus.FOUND
        assert probe.version is not None
        assert probe.version.normalized == (1, 2, 3)

    def test_not_installed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("crossby.utils.versioning.shutil.which", lambda _b: None)
        probe = versioning.probe_binary_version("x")
        assert probe.status is versioning.VersionProbeStatus.NOT_INSTALLED
        assert probe.version is None

    def test_timed_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._installed(monkeypatch)

        def boom(*_a: object, **_k: object) -> object:
            raise subprocess.TimeoutExpired(cmd="x", timeout=5)

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", boom)
        probe = versioning.probe_binary_version("x")
        assert probe.status is versioning.VersionProbeStatus.TIMED_OUT
        assert probe.version is None

    def test_a_bound_of_zero_counts_as_timed_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._installed(monkeypatch)
        probe = versioning.probe_binary_version("x", timeout_seconds=0)
        assert probe.status is versioning.VersionProbeStatus.TIMED_OUT

    def test_failed_on_an_os_error_or_a_nonzero_exit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._installed(monkeypatch)

        def boom(*_a: object, **_k: object) -> object:
            raise OSError("permission denied")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", boom)
        assert versioning.probe_binary_version("x").status is versioning.VersionProbeStatus.FAILED

        def nonzero(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args=[], returncode=1, stdout="v9.9.9", stderr="")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", nonzero)
        assert versioning.probe_binary_version("x").status is versioning.VersionProbeStatus.FAILED

    def test_unparseable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._installed(monkeypatch)

        def fake_run(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="no number", stderr="")

        monkeypatch.setattr("crossby.utils.versioning._run_version_probe", fake_run)
        probe = versioning.probe_binary_version("x")
        assert probe.status is versioning.VersionProbeStatus.UNPARSEABLE
        assert probe.version is None
