"""Frozen compatibility fixtures must replay without network or guest-state writes."""

import json

import pytest

from scripts.replay_compatibility import FIXTURE, replay

CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_frozen_contract(case, monkeypatch, tmp_path):
    from app.legado_rule import source_state

    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    result = replay(case)
    assert result["passed"], result
