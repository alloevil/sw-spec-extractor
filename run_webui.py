"""Convenience launcher for the SolidWorks Spec Extractor local Web UI."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from sw_spec_extractor.webui import main

if __name__ == "__main__":
    main()
