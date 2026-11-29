import base64
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger

TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


class TestPosAdminPinRestoreAndTrends(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "admin_test.sqlite3"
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

    def _post_json(self, path: str, payload: dict, pin: str = "") -> dict:
        headers = {"Content-Type": "application/json"}
        if pin:
            headers["X-Manager-Pin"] = pin
        req = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urlopen(req, timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _get_json(self, path: str) -> dict:
        with urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_pbkdf2_manager_pin_blocks_unauthorized_void_and_settings_without_leaking_hash(self) -> None:
        self._post_json(
            "/api/products",
            {"barcode": "88501", "name": "น้ำดื่ม", "price_baht": "10.00", "stock_qty": 20},
        )
        sale = self._post_json(
            "/api/checkout",
            {"items": [{"barcode": "88501", "qty": 1}], "payment_method": "CASH", "cash_received_baht": "10.00"},
        )["receipt"]
        rid = sale.get("id") or sale.get("receipt_id")

        res = self._post_json(
            "/api/settings",
            {"shop_name": "ร้านล็อกPIN", "promptpay_id": "0812345678", "new_manager_pin": "2569"},
        )
        self.assertTrue(res["pin_enabled"])
        cfg = self._get_json("/api/settings")
        self.assertNotIn("_pin_hash", cfg["settings"])
        self.assertNotIn("_pin_salt", cfg["settings"])

        # Unauthorized void without PIN -> 403
        with self.assertRaises(HTTPError) as ctx:
            self._post_json("/api/void", {"receipt_id": rid})
        self.assertEqual(ctx.exception.code, 403)

        # Wrong PIN -> 403
        with self.assertRaises(HTTPError) as ctx2:
            self._post_json("/api/void", {"receipt_id": rid}, pin="0000")
        self.assertEqual(ctx2.exception.code, 403)

        # Correct PIN -> 200 OK
        ok_void = self._post_json("/api/void", {"receipt_id": rid}, pin="2569")
        self.assertTrue(ok_void["ok"])

    def test_web_zip_restore_recovers_database_and_product_photos_live(self) -> None:
        self._post_json(
            "/api/products",
            {
                "barcode": "885700",
                "name": "กาแฟสดคั่วบด",
                "category": "เครื่องดื่ม",
                "price_baht": "45.00",
                "cost_baht": "25.00",
                "stock_qty": 15,
                "image_data": f"data:image/png;base64,{TINY_PNG_B64}",
            },
        )
        with urlopen(f"http://127.0.0.1:{self.port}/api/backup/full.zip", timeout=5) as resp:
            backup_zip = resp.read()

        # Mutate live store into a blank/different state
        self._post_json(
            "/api/products",
            {"barcode": "885700", "name": "ชื่อถูกแก้ผิด", "price_baht": "1.00", "stock_qty": 0, "clear_image": True},
        )
        self.assertFalse(self._get_json("/api/products?barcode=885700")["product"]["has_image"])

        # Restore via Web API in 1 click
        restore_req = Request(
            f"http://127.0.0.1:{self.port}/api/restore/zip",
            data=backup_zip,
            headers={"Content-Type": "application/zip"},
            method="POST",
        )
        with urlopen(restore_req, timeout=5) as resp:
            restored = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(restored["restored_products"], 1)
        self.assertEqual(restored["restored_images"], 1)

        recovered = self._get_json("/api/products?barcode=885700")["product"]
        self.assertEqual(recovered["name"], "กาแฟสดคั่วบด")
        self.assertEqual(recovered["stock_qty"], 15)
        self.assertTrue(recovered["has_image"])

    def test_web_zip_restore_rejects_corrupted_archive_cleanly(self) -> None:
        req = Request(
            f"http://127.0.0.1:{self.port}/api/restore/zip",
            data=b"NOT_A_VALID_ZIP",
            headers={"Content-Type": "application/zip"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req, timeout=4)
        self.assertEqual(ctx.exception.code, 400)

    def test_multi_period_analytics_1d_7d_and_30d_daily_trends(self) -> None:
        today = datetime.now().date()
        five_days_ago = (today - timedelta(days=5)).strftime("%Y-%m-%d")
        twenty_days_ago = (today - timedelta(days=20)).strftime("%Y-%m-%d")
        today_str = today.strftime("%Y-%m-%d")

        with self.ledger._lock, self.ledger.conn:
            self.ledger.conn.executemany(
                """
                INSERT INTO receipt_cost_snapshots
                    (receipt_id, barcode, category, qty, unit_price_satang, unit_cost_satang, sold_date, voided)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                [
                    (101, "8851", "เครื่องดื่ม", 2, 2000, 1200, today_str),
                    (102, "8852", "อาหารแห้ง", 3, 1000, 700, five_days_ago),
                    (103, "8853", "ของใช้", 1, 5000, 3500, twenty_days_ago),
                ],
            )

        a1 = self._get_json("/api/analytics?days=1")["analytics"]
        a7 = self._get_json("/api/analytics?days=7")["analytics"]
        a30 = self._get_json("/api/analytics?days=30")["analytics"]

        self.assertEqual(a1["revenue_satang"], 4000)
        self.assertEqual(len(a1["daily_trend"]), 1)

        self.assertEqual(a7["revenue_satang"], 7000)
        self.assertEqual(a7["gross_profit_satang"], 2500)
        self.assertEqual(len(a7["daily_trend"]), 7)

        self.assertEqual(a30["revenue_satang"], 12000)
        self.assertEqual(a30["gross_profit_satang"], 4000)
        self.assertEqual(len(a30["daily_trend"]), 30)

    def test_ui_exposes_backup_restore_modal_and_trend_controls(self) -> None:
        with urlopen(f"http://127.0.0.1:{self.port}/", timeout=4) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn('id="backup-modal"', html)
        self.assertIn('id="restore-zip-input"', html)
        self.assertIn('id="analytics-trend-chart"', html)
        self.assertIn('data-days="30"', html)


if __name__ == "__main__":
    unittest.main()
