"""Lets the tests run from inside quant_engine/ as well as from the repo root.

Several tests import `quant_engine.*`, which resolves only when the repo root
is on the import path. CI runs `python -m pytest quant_engine/tests/` from the
root; this file makes `cd quant_engine && python -m pytest tests/` work too.
"""
import sys
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parents[2])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
