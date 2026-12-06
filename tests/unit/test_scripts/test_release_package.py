"""Packaging gates reject missing source/data and mismatched distribution metadata."""

from __future__ import annotations

import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, Path, Path]:
    scripts = Path(__file__).resolve().parents[3] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location("package_checks", scripts / "check_package.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / "source"
    package = source / "src" / "sample"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('__version__ = "1.2.3"\n')
    (package / "models.json").write_text('{"model":"sample"}\n')
    (source / "pyproject.toml").write_text(
        '[project]\nname="sample-cli"\nversion="1.2.3"\n'
        '[project.scripts]\nsample="sample.cli:main"\n'
    )
    dist = tmp_path / "dist"
    dist.mkdir()
    metadata = b"Metadata-Version: 2.4\nName: sample-cli\nVersion: 1.2.3\n\n"
    with zipfile.ZipFile(dist / "sample_cli-1.2.3-py3-none-any.whl", "w") as archive:
        archive.writestr("sample_cli-1.2.3.dist-info/METADATA", metadata)
        for path in package.iterdir():
            archive.writestr("sample/" + path.name, path.read_bytes())
    with tarfile.open(dist / "sample_cli-1.2.3.tar.gz", "w:gz") as archive:
        files = {"PKG-INFO": metadata, "pyproject.toml": (source / "pyproject.toml").read_bytes()}
        files.update({"src/sample/" + path.name: path.read_bytes() for path in package.iterdir()})
        for name, payload in files.items():
            entry = tarfile.TarInfo("sample_cli-1.2.3/" + name)
            entry.size = len(payload)
            archive.addfile(entry, io.BytesIO(payload))
    (dist / ".gitignore").write_text("*\n")
    return module, source, dist


def test_packaged_sources_and_data_agree(artifacts: tuple[ModuleType, Path, Path]) -> None:
    module, source, directory = artifacts
    module.inspect(directory, root=source)


@pytest.mark.parametrize("change", ["missing-data", "changed-source", "wrong-version"])
def test_wheel_integrity_failures_are_rejected(
    artifacts: tuple[ModuleType, Path, Path], change: str
) -> None:
    module, source, directory = artifacts
    path = directory / "sample_cli-1.2.3-py3-none-any.whl"
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    if change == "missing-data":
        del files["sample/models.json"]
    elif change == "changed-source":
        files["sample/__init__.py"] = b"unreviewed source"
    else:
        name = "sample_cli-1.2.3.dist-info/METADATA"
        files[name] = files[name].replace(b"1.2.3", b"9.9.9")
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    with pytest.raises((ValueError, KeyError)):
        module.inspect(directory, root=source)


def test_source_archive_must_preserve_reviewed_project_metadata(
    artifacts: tuple[ModuleType, Path, Path],
) -> None:
    module, source, directory = artifacts
    (source / "pyproject.toml").write_text(
        (source / "pyproject.toml").read_text() + "\n# changed after build\n"
    )
    with pytest.raises(ValueError, match="project metadata"):
        module.inspect(directory, root=source)
