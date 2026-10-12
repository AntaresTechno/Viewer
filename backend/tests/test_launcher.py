"""Dependency failures cannot publish success; doctor does not change project files."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "viewer_launcher", Path(__file__).resolve().parents[2] / "viewer.py"
)
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)


@pytest.fixture
def project(monkeypatch, tmp_path):
    backend = tmp_path / "backend"
    backend.mkdir()
    python = backend / ".venv/python"
    python.parent.mkdir()
    python.touch()
    for name in (
        "requirements.txt",
        "requirements-dev.txt",
        "requirements.lock.txt",
        "requirements-dev.lock.txt",
    ):
        (backend / name).write_text("example==1.0\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    monkeypatch.setattr(launcher, "BACKEND", backend)
    monkeypatch.setattr(launcher, "FRONTEND", tmp_path / "frontend")
    monkeypatch.setattr(launcher, "CACHE", tmp_path / ".cache")
    monkeypatch.setattr(launcher, "PYTHON", python)
    monkeypatch.setattr(launcher.shutil, "which", lambda _: "tool")
    return tmp_path


def test_failed_install_does_not_write_success_marker(project, monkeypatch):
    def command(args, **kwargs):
        if "sync" in args:
            raise subprocess.CalledProcessError(1, args)
        return "[3, 12]"

    monkeypatch.setattr(launcher, "command", command)
    with pytest.raises(subprocess.CalledProcessError):
        launcher.sync_backend()
    assert not (launcher.CACHE / "backend-sync.json").exists()


def test_matching_fingerprint_still_repairs_incomplete_environment(
    project, monkeypatch
):
    commands = []

    def command(args, **kwargs):
        commands.append(args)
        return "[3, 12]" if "-c" in args else ""

    monkeypatch.setattr(launcher, "command", command)
    monkeypatch.setattr(launcher, "backend_complete", lambda _: True)
    launcher.sync_backend()
    original = (launcher.CACHE / "backend-sync.json").read_bytes()
    commands.clear()
    launcher.sync_backend()
    assert not commands
    complete = iter((False, True))
    monkeypatch.setattr(launcher, "backend_complete", lambda _: next(complete))
    launcher.sync_backend()
    assert any("sync" in args for args in commands)
    assert (launcher.CACHE / "backend-sync.json").read_bytes() == original


def test_universal_markers_respect_platform(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    assert not launcher.marker_applies(
        "sys_platform != 'win32' and sys_platform != 'cygwin'"
    )
    assert launcher.marker_applies("sys_platform == 'win32'")
    with pytest.raises(ValueError):
        launcher.marker_applies("__import__('os').system('invalid')")


def test_doctor_never_creates_directories_or_runs_install(project, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "environment_settings", lambda: {})
    monkeypatch.setattr(launcher, "backend_complete", lambda _: False)
    commands = []

    def command(args, **kwargs):
        commands.append(args)
        assert args[-1] == "--version"
        return "version"

    monkeypatch.setattr(launcher, "command", command)
    original = {
        path.relative_to(project): path.read_bytes()
        for path in project.rglob("*")
        if path.is_file()
    }
    launcher.doctor()
    report = json.loads(capsys.readouterr().out)
    assert report["backend_complete"] is False
    assert len(commands) == 3
    assert {
        path.relative_to(project): path.read_bytes()
        for path in project.rglob("*")
        if path.is_file()
    } == original
    assert not launcher.CACHE.exists()
