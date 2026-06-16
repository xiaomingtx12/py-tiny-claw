from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tiny_claw.config import load_env_file
from tiny_claw.cli import main

load_env_file(ROOT / ".env")


if __name__ == "__main__":
    raise SystemExit(main())
