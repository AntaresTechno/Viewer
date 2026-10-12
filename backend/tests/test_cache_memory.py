"""A source session must survive independent URL and parsing JS scopes."""

import uuid

from app.legado_rule import memory_cache, source_state
from app.legado_rule.analyze_rule import AnalyzeRule


def test_memory_survives_scopes_without_persisting_state(monkeypatch, tmp_path):
    path = tmp_path / "state.json"
    monkeypatch.setattr(source_state, "_STATE_PATH", path)
    key = uuid.uuid4().hex
    source = {"bookSourceUrl": "https://rules.example"}
    first, second = AnalyzeRule(source=source), AnalyzeRule(source=source)
    first.eval_js(f"cache.putMemory('{key}',JSON.stringify({{session:'guest'}}));")
    assert (
        second.eval_js(f"JSON.parse(cache.getFromMemory('{key}')).session") == "guest"
    )
    assert not path.exists()
    second.eval_js(f"cache.deleteMemory('{key}');")
    assert first.eval_js(f"cache.getFromMemory('{key}')") is None


def test_memory_is_lru_bounded_and_overwrites_update_size(monkeypatch):
    monkeypatch.setattr(memory_cache, "MAX_BYTES", 12)
    monkeypatch.setattr(memory_cache, "_VALUES", memory_cache.OrderedDict())
    monkeypatch.setattr(memory_cache, "_size", 0)
    memory_cache.put("a", "aaaa")
    memory_cache.put("b", "bbbb")
    assert memory_cache.get("a") == "aaaa"
    memory_cache.put("c", "cccc")
    assert memory_cache.get("b") is None
    memory_cache.put("a", "x")
    assert memory_cache.get("a") == "x"
    memory_cache.put("oversized", "x" * 13)
    assert memory_cache.get("oversized") is None


def test_cache_disk_deadline_does_not_expire_memory_and_empty_is_not_null(
    monkeypatch, tmp_path
):
    from app.legado_rule.source_bridge import CacheBridge

    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "cache.json")
    cache = CacheBridge()
    key = uuid.uuid4().hex
    cache.put(key, "", 1)
    clock = source_state.time.time()
    monkeypatch.setattr(source_state.time, "time", lambda: clock + 2)
    assert cache.get(key) == ""
    assert cache.get(key, True) is None
    cache.delete(key)
    assert cache.get(key) is None


def test_typed_cache_bounds_and_file_namespace(monkeypatch, tmp_path):
    from app.legado_rule.source_bridge import CacheBridge

    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "cache.json")
    cache = CacheBridge()
    key = uuid.uuid4().hex
    cache.put(key, "2147483648")
    assert cache.getInt(key) is None
    assert cache.getLong(key) == 2147483648
    cache.put(key, " 1")
    assert cache.getInt(key) is None
    cache.put(key, "1.25")
    assert cache.getDouble(key) == cache.getFloat(key) == 1.25
    cache.putFile(key, "file")
    assert cache.getFile(key) == "file"
    assert cache.get(key) == "1.25"
    cache.delete(key)
    assert cache.getFile(key) is None
