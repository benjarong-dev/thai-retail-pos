import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.pos.ledger import PosLedger
from src.pos.paths import get_app_data_dir, get_bundle_dir


class TestStandaloneExePackaging(unittest.TestCase):
    def test_source_mode_paths_resolve_cleanly(self) -> None:
        self.assertTrue((get_bundle_dir() / "sql" / "schema.sql").is_file())
        self.assertTrue((get_bundle_dir() / "web" / "index.html").is_file())
        self.assertEqual(get_app_data_dir(), Path.cwd().resolve() / "data")

    def test_run_pos_launcher_syntax_and_cli_help(self) -> None:
        launcher = Path(__file__).resolve().parents[1] / "run_pos.py"
        proc = subprocess.run(
            [sys.executable, str(launcher), "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("Thai Retail POS", proc.stdout)

    def test_frozen_exe_mode_separates_temp_bundle_from_persistent_data_dir(self) -> None:
        real_bundle = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            resolved_tmp = Path(tmp).resolve()
            fake_exe = resolved_tmp / "POSFolder" / "ThaiRetailPOS.exe"
            fake_exe.parent.mkdir(parents=True, exist_ok=True)
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(real_bundle), create=True),
                patch.object(sys, "executable", str(fake_exe)),
            ):
                self.assertEqual(get_bundle_dir(), real_bundle)
                self.assertEqual(get_app_data_dir(), fake_exe.parent / "data")

                db_file = get_app_data_dir() / "pos_store.sqlite3"
                db_file.parent.mkdir(parents=True, exist_ok=True)
                ledger = PosLedger(db_file)
                ledger.upsert_product("8850001", "สินค้าทดสอบ EXE", 1500, 10)
                self.assertEqual(len(ledger.list_products()), 1)
                ledger.close()


if __name__ == "__main__":
    unittest.main()
