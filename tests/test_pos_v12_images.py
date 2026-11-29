import base64
import io
import json
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger

TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
TINY_PNG_BYTES = base64.b64decode(TINY_PNG_B64)
MINIMAL_JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


class TestPosV12RealProductPhotos(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "v12_store.sqlite3"
        self.ledger = PosLedger(self.db_path)
        self.server = create_pos_http_server("127.0.0.1", 0, self.ledger)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.ledger.close()
        self.tmp.cleanup()

    def _post_json(self, path: str, payload: dict) -> dict:
        req = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _get_json(self, path: str) -> dict:
        with urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_upload_real_photo_stores_file_on_disk_and_serves_etag_304(self) -> None:
        self._post_json(
            "/api/products",
            {
                "barcode": "8850999320007",
                "name": "น้ำดื่มคริสตัล 600ml",
                "category": "เครื่องดื่ม",
                "price_baht": "10.00",
                "cost_baht": "6.50",
                "stock_qty": 48,
                "image_data": f"data:image/png;base64,{TINY_PNG_B64}",
            },
        )
        saved_file = self.ledger.images_dir / "8850999320007.png"
        self.assertTrue(saved_file.is_file())
        self.assertEqual(saved_file.read_bytes(), TINY_PNG_BYTES)

        prod = self._get_json("/api/products?barcode=8850999320007")["product"]
        self.assertTrue(prod["has_image"])
        self.assertEqual(prod["image_data"], "")

        with urlopen(f"http://127.0.0.1:{self.port}{prod['image_url']}", timeout=4) as resp:
            body = resp.read()
            etag = resp.headers.get("ETag")
            ctype = resp.headers.get("Content-Type")
        self.assertEqual(body, TINY_PNG_BYTES)
        self.assertEqual(ctype, "image/png")
        self.assertIsNotNone(etag)

        cached_req = Request(
            f"http://127.0.0.1:{self.port}{prod['image_url']}",
            headers={"If-None-Match": etag},
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(cached_req, timeout=4)
        self.assertEqual(ctx.exception.code, 304)

    def test_drop_in_folder_barcode_photo_auto_detected_immediately(self) -> None:
        self._post_json(
            "/api/products",
            {"barcode": "8851959132012", "name": "โค้กกระป๋อง", "price_baht": "16.00", "stock_qty": 24},
        )
        # Store owner drops 8851959132012.jpg directly into data/images/
        (self.ledger.images_dir / "8851959132012.jpg").write_bytes(MINIMAL_JPG_BYTES)

        prod = self._get_json("/api/products?barcode=8851959132012")["product"]
        self.assertTrue(prod["has_image"])
        with urlopen(f"http://127.0.0.1:{self.port}{prod['image_url']}", timeout=4) as resp:
            self.assertEqual(resp.headers.get("Content-Type"), "image/jpeg")
            self.assertEqual(resp.read(), MINIMAL_JPG_BYTES)

    def test_bulk_zip_photo_import_maps_barcodes_and_blocks_zip_slip(self) -> None:
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("8851001.png", TINY_PNG_BYTES)
            zf.writestr("drinks/8851002.jpg", MINIMAL_JPG_BYTES)
            zf.writestr("../../outside_escape.png", TINY_PNG_BYTES)
            zf.writestr("notes.txt", b"ignore me")

        req = Request(
            f"http://127.0.0.1:{self.port}/api/images/import-zip",
            data=zbuf.getvalue(),
            headers={"Content-Type": "application/zip"},
            method="POST",
        )
        with urlopen(req, timeout=4) as resp:
            res = json.loads(resp.read().decode("utf-8"))

        self.assertEqual(res["imported_count"], 2)
        self.assertTrue((self.ledger.images_dir / "8851001.png").is_file())
        self.assertTrue((self.ledger.images_dir / "8851002.jpg").is_file())
        self.assertFalse((Path(self.tmp.name).parent / "outside_escape.png").exists())

    def test_rejects_svg_xss_or_corrupt_executable_upload(self) -> None:
        evil_svg = base64.b64encode(b"<svg><script>alert(1)</script></svg>").decode("ascii")
        req = Request(
            f"http://127.0.0.1:{self.port}/api/products",
            data=json.dumps(
                {
                    "barcode": "885666",
                    "name": "ของทดสอบ",
                    "price_baht": "10.00",
                    "stock_qty": 5,
                    "image_data": f"data:image/svg+xml;base64,{evil_svg}",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req, timeout=4)
        self.assertEqual(ctx.exception.code, 400)

    def test_full_zip_backup_bundles_sqlite_and_real_product_images(self) -> None:
        self._post_json(
            "/api/products",
            {
                "barcode": "885777",
                "name": "ข้าวหอมมะลิแท้",
                "price_baht": "165.00",
                "stock_qty": 12,
                "image_data": f"data:image/png;base64,{TINY_PNG_B64}",
            },
        )
        with urlopen(f"http://127.0.0.1:{self.port}/api/backup/full.zip", timeout=5) as resp:
            zip_raw = resp.read()

        with zipfile.ZipFile(io.BytesIO(zip_raw), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("pos_store.sqlite3", names)
            self.assertIn("images/885777.png", names)
            self.assertIn("manifest.json", names)
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["version"], "1.2.0")
            self.assertEqual(manifest["product_images_count"], 1)

    def test_legacy_v11_inline_base64_auto_migrates_to_disk_image_file(self) -> None:
        v11_db = Path(self.tmp.name) / "legacy_sub" / "v11.sqlite3"
        v11_db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(v11_db))
        conn.execute(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                barcode TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                price_satang INTEGER NOT NULL,
                stock_qty INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                category TEXT NOT NULL DEFAULT 'ทั่วไป',
                cost_satang INTEGER NOT NULL DEFAULT 0,
                reorder_point INTEGER NOT NULL DEFAULT 5,
                image_data TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            "INSERT INTO products (barcode, name, price_satang, stock_qty, image_data) VALUES (?, ?, ?, ?, ?)",
            ("8854321", "สินค้าจากรุ่น1.1", 2500, 8, f"data:image/png;base64,{TINY_PNG_B64}"),
        )
        conn.commit()
        conn.close()

        upgraded = PosLedger(v11_db)
        try:
            self.assertTrue((v11_db.parent / "images" / "8854321.png").is_file())
            item = upgraded.get_product_by_barcode("8854321")
            self.assertTrue(item["has_image"])
            raw_col = upgraded.conn.execute(
                "SELECT image_data FROM products WHERE barcode = '8854321'"
            ).fetchone()[0]
            self.assertEqual(raw_col, "")
        finally:
            upgraded.close()


if __name__ == "__main__":
    unittest.main()
