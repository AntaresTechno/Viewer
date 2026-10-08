"""Run backend tests without using the production book-source session file."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    import pytest
    from app.legado_rule import source_state

    original = source_state._STATE_PATH
    with TemporaryDirectory(prefix="viewer-pytest-") as temporary:
        source_state._STATE_PATH = Path(temporary) / "guest-state.json"
        try:
            return pytest.main(sys.argv[1:])
        finally:
            source_state._STATE_PATH = original


if __name__ == "__main__":
    raise SystemExit(main())
