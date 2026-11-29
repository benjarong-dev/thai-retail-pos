"""Cross-platform PyInstaller builder for Windows (.exe) and Linux standalone binaries."""

import os
import platform
import PyInstaller.__main__


def build() -> None:
    sep = os.pathsep
    exe_name = "ThaiRetailPOS" if platform.system() == "Windows" else "ThaiRetailPOS-Linux-x64"
    PyInstaller.__main__.run(
        [
            "run_pos.py",
            "--name",
            exe_name,
            "--onefile",
            "--clean",
            "--noconfirm",
            "--paths=.",
            f"--add-data=sql{sep}sql",
            f"--add-data=web{sep}web",
        ]
    )


if __name__ == "__main__":
    build()
