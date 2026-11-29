"""Verify compiled standalone executable launches cleanly and stage release asset."""

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> None:
    built_path = Path(sys.argv[1]).resolve()
    asset_path = Path(sys.argv[2]).resolve()
    if not built_path.is_file():
        raise FileNotFoundError(f"Compiled binary missing: {built_path}")

    res = subprocess.run([str(built_path), "--help"], capture_output=True, text=True, check=True)
    if "Thai Retail POS" not in res.stdout:
        raise RuntimeError("Unexpected CLI output from compiled binary.")

    shutil.copy2(built_path, asset_path)
    print(f"Verified & staged {asset_path.name} ({asset_path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
