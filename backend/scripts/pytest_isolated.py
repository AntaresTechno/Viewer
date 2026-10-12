"""Run backend tests without using the production book-source session file."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    import pytest

    from app.legado_rule import source_state

    original = source_state._STATE_PATH
    temporary_root = ROOT / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="viewer-pytest-", dir=temporary_root) as temporary:
        source_state._STATE_PATH = Path(temporary) / "guest-state.json"
        try:
            return pytest.main(
                ["--basetemp", str(Path(temporary) / "pytest"), *sys.argv[1:]]
            )
        finally:
            source_state._STATE_PATH = original


if __name__ == "__main__":
    raise SystemExit(main())
