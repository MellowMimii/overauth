#!/usr/bin/env python3
"""Compatibility entry point; use `overauth audit` for new integrations."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from overauth.cli import main


if __name__ == "__main__":
    main(["audit", *sys.argv[1:]])
