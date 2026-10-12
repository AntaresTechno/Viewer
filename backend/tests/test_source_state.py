"""Atomic state updates tolerate transient Windows sharing violations."""

import json
from pathlib import Path

import pytest

from app.legado_rule import source_state


@pytest.mark.parametrize("blocked_attempts", [2, 5])
def test_atomic_state_replace_retries_and_keeps_old_data_on_failure(
    monkeypatch, tmp_path, blocked_attempts
):
    state = tmp_path / "state.json"
    old = {"cookies": {"example.test": "token=old"}}
    new = {"cookies": {"example.test": "token=new"}}
    state.write_text(json.dumps(old), encoding="utf-8")
    monkeypatch.setattr(source_state, "_STATE_PATH", state)
    monkeypatch.setattr(source_state.time, "sleep", lambda _: None)
    real_replace = Path.replace
    attempts = []

    def replace(path, target):
        attempts.append(1)
        if len(attempts) <= blocked_attempts:
            raise PermissionError("Windows sharing violation")
        return real_replace(path, target)

    monkeypatch.setattr(Path, "replace", replace)
    if blocked_attempts == 5:
        with pytest.raises(PermissionError):
            source_state._save(new)
        assert json.loads(state.read_text(encoding="utf-8")) == old
    else:
        source_state._save(new)
        assert json.loads(state.read_text(encoding="utf-8")) == new
    assert len(attempts) == min(blocked_attempts + 1, 5)
    assert not state.with_suffix(".json.tmp").exists()
