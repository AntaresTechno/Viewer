import pytest

from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.js_bridge import JavaBridge


@pytest.mark.parametrize(
    "method,text,expected",
    [
        ("t2s", "繁體漫畫與章節", "繁体漫画与章节"),
        ("s2t", "简体漫画与章节", "簡體漫畫與章節"),
        ("t2s", None, ""),
        ("s2t", "", ""),
    ],
)
def test_chinese_conversion_available_to_python_and_js(method, text, expected):
    assert getattr(JavaBridge(), method)(text) == expected
    ar = AnalyzeRule(source={"bookSourceUrl": "https://comic.test"})
    ar.set_content(text or "")
    assert ar.get_string(f"<js>java.{method}(result)</js>") == expected
