#!/usr/bin/env python3
"""Launcher para rodar diretamente do repositório (sem instalação)."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from touchpad_auto_disable.main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
