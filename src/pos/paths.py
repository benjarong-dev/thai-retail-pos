"""Runtime path helper for source mode and PyInstaller frozen executables."""

import sys
from pathlib import Path


def is_frozen_exe() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    if is_frozen_exe() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parents[2]


def get_app_data_dir() -> Path:
    if is_frozen_exe():
        return Path(sys.executable).resolve().parent / "data"
    return Path.cwd().resolve() / "data"
