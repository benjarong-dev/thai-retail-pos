import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger


class TestPosV11Features(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "v11_test.sqlite3"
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

    def _post(self, path: str, payload: dict) -> dict:
        req = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=3) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _get(self, path: str) -> dict:
        with urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=3) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_product_category_image_cost_and_low_stock_alert(self) -> None:
        tiny_img = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        self._post(
            "/api/products",
            {
                "barcode": "8859001",
                "name": "ไข่ไก่เบอร์ 1",
                "category": "นม/ของสด",
                "price_baht": "48.00",
                "cost_baht": "38.00",
                "stock_qty": 3,
                "reorder_point": 5,
                "image_data": tiny_img,
            },
        )
        self._post(
            "/api/products",
            {
                "barcode": "8859002",
                "name": "น้ำอัดลม",
                "category": "เครื่องดื่ม",
                "price_baht": "16.00",
                "cost_baht": "11.00",
                "stock_qty": 30,
                "reorder_point": 6,
            },
        )
        low_only = self._get("/api/products?low_stock=1")["products"]
        self.assertEqual(len(low_only), 1)
        self.assertEqual(low_only[0]["barcode"], "8859001")
        self.assertEqual(low_only[0]["unit_profit_satang"], 1000)
        self.assertTrue(low_only[0]["has_image"])
        self.assertIn("/api/images/8859001", low_only[0]["image_url"])
        self.assertEqual(low_only[0]["image_data"], "")

        drinks = self._get("/api/products?category=%E0%B9%80%E0%B8%84%E0%B8%A3%E0%B8%B7%E0%B9%88%E0%B8%AD%E0%B8%87%E0%B8%94%E0%B8%B7%E0%B9%88%E0%B8%A1")["products"]
        self.assertEqual(len(drinks), 1)
        self.assertEqual(drinks[0]["barcode"], "8859002")

    def test_profit_and_margin_calculation_excludes_voided_bills(self) -> None:
        self._post(
            "/api/products",
            {
                "barcode": "885777",
                "name": "กาแฟกระป๋อง",
                "category": "เครื่องดื่ม",
                "price_baht": "20.00",
                "cost_baht": "12.00",
                "stock_qty": 20,
            },
        )
        sale1 = self._post(
            "/api/checkout",
            {"items": [{"barcode": "885777", "qty": 2}], "payment_method": "CASH", "cash_received_baht": "40.00"},
        )["receipt"]
        sale2 = self._post(
            "/api/checkout",
            {"items": [{"barcode": "885777", "qty": 1}], "payment_method": "CASH", "cash_received_baht": "20.00"},
        )["receipt"]
        self.assertEqual(sale1["gross_profit_satang"], 1600)

        rid2 = sale2.get("id") or sale2.get("receipt_id")
        self._post("/api/void", {"receipt_id": rid2})

        analytics = self._get("/api/analytics")["analytics"]
        self.assertEqual(analytics["revenue_satang"], 4000)
        self.assertEqual(analytics["cost_satang"], 2400)
        self.assertEqual(analytics["gross_profit_satang"], 1600)
        self.assertEqual(analytics["gross_margin_pct"], 40.0)

    def test_hold_bill_park_list_and_pop_lifecycle(self) -> None:
        self._post(
            "/api/products",
            {"barcode": "885111", "name": "น้ำแข็งหลอด", "price_baht": "10.00", "stock_qty": 25},
        )
        parked = self._post(
            "/api/holds",
            {"note": "ลูกค้าไปหยิบไข่เพิ่ม", "items": [{"barcode": "885111", "qty": 3}]},
        )["hold"]
        self.assertEqual(parked["total_satang"], 3000)

        holds = self._get("/api/holds")["holds"]
        self.assertEqual(len(holds), 1)

        recalled = self._post("/api/holds/pop", {"hold_id": parked["id"]})["hold"]
        self.assertEqual(recalled["items"][0]["qty"], 3)
        self.assertEqual(len(self._get("/api/holds")["holds"]), 0)

    def test_hot_sqlite_backup_download_produces_valid_sqlite_db(self) -> None:
        self._post(
            "/api/products",
            {"barcode": "885999", "name": "ข้าวหอมมะลิ", "price_baht": "160.00", "cost_baht": "130.00", "stock_qty": 10},
        )
        with urlopen(f"http://127.0.0.1:{self.port}/api/backup/sqlite", timeout=5) as resp:
            raw = resp.read()
        self.assertTrue(raw.startswith(b"SQLite format 3\x00"))

        backup_file = Path(self.tmp.name) / "downloaded_backup.sqlite3"
        backup_file.write_bytes(raw)
        conn = sqlite3.connect(str(backup_file))
        try:
            row = conn.execute("SELECT name, cost_satang FROM products WHERE barcode = '885999'").fetchone()
            self.assertEqual(row[0], "ข้าวหอมมะลิ")
            self.assertEqual(row[1], 13000)
        finally:
            conn.close()

    def test_csv_import_export_preserves_v11_category_cost_and_reorder(self) -> None:
        csv_text = "barcode,name,price_baht,stock_qty,category,cost_baht,reorder_point\n885333,ซอสปรุงรส,28.00,14,เครื่องปรุง,21.50,4\n"
        res = self._post("/api/products/import-csv", {"csv_text": csv_text})
        self.assertEqual(res["imported_count"], 1)

        prod = self._get("/api/products?barcode=885333")["product"]
        self.assertEqual(prod["category"], "เครื่องปรุง")
        self.assertEqual(prod["cost_satang"], 2150)
        self.assertEqual(prod["reorder_point"], 4)

    def test_existing_v10_database_auto_migrates_to_v11_cleanly(self) -> None:
        legacy_db = Path(self.tmp.name) / "legacy_v10.sqlite3"
        raw_conn = sqlite3.connect(str(legacy_db))
        raw_conn.execute(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                barcode TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                price_satang INTEGER NOT NULL,
                stock_qty INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        raw_conn.execute(
            "INSERT INTO products (barcode, name, price_satang, stock_qty, active) VALUES ('885000', 'ของเดิมรุ่น1', 1500, 9, 1)"
        )
        raw_conn.commit()
        raw_conn.close()

        migrated = PosLedger(legacy_db)
        try:
            item = migrated.get_product_by_barcode("885000")
            self.assertIsNotNone(item)
            self.assertEqual(item["category"], "ทั่วไป")
            self.assertEqual(item["cost_satang"], 0)
        finally:
            migrated.close()


if __name__ == "__main__":
    unittest.main()
