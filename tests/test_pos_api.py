import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger


class TestPosHttpApiStep2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.spool_path = Path(self.tmp.name) / "thermal_spool.bin"
        self.ledger = PosLedger(Path(self.tmp.name) / "api_store.sqlite3")
        self.server = create_pos_http_server(
            "127.0.0.1",
            0,
            self.ledger,
            shop_name="ร้านค้าชุมชนทดสอบ",
            promptpay_id="0891234567",
            printer_target={"mode": "device", "path": str(self.spool_path)},
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.ledger.close()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=3) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_health_and_product_registration(self) -> None:
        code, health = self._req("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])

        code, created = self._req(
            "POST",
            "/api/products",
            {"barcode": "8850123456789", "name": "กาแฟกระป๋อง", "price_baht": "15.50", "stock_qty": 30},
        )
        self.assertEqual(code, 201)
        self.assertTrue(created["ok"])

        code, lookup = self._req("GET", "/api/products?barcode=8850123456789")
        self.assertEqual(code, 200)
        self.assertEqual(lookup["product"]["price_satang"], 1550)

    def test_full_shift_lifecycle_checkout_spool_and_drawer_variance(self) -> None:
        self._req("POST", "/api/products", {"barcode": "885111", "name": "ไข่ไก่แพ็ก", "price_baht": "45.00", "stock_qty": 10})
        self._req("POST", "/api/products", {"barcode": "885222", "name": "น้ำปลาแท้", "price_baht": "32.50", "stock_qty": 10})

        code, shift_open = self._req("POST", "/api/shifts/open", {"cashier_name": "แม่ค้ากะเช้า", "opening_cash_baht": "500.00"})
        self.assertEqual(code, 201)
        shift_id = shift_open["shift"]["id"]

        # Sale 1: CASH 45.00 + 32.50 = 77.50 baht (7750 satang) -> triggers ESC/POS spool write
        code, sale1 = self._req(
            "POST",
            "/api/checkout",
            {
                "items": [{"barcode": "885111", "qty": 1}, {"barcode": "885222", "qty": 1}],
                "payment_method": "CASH",
                "cash_received_baht": "100.00",
            },
        )
        self.assertEqual(code, 201)
        self.assertTrue(sale1["printed"])
        self.assertEqual(sale1["receipt"]["change_satang"], 2250)
        self.assertTrue(self.spool_path.exists() and self.spool_path.stat().st_size > 40)

        # Sale 2: PROMPTPAY 45.00 baht (should NOT affect physical cash in drawer)
        code, sale2 = self._req(
            "POST",
            "/api/checkout",
            {"items": [{"barcode": "885111", "qty": 1}], "payment_method": "PROMPTPAY"},
        )
        self.assertEqual(code, 201)

        # Close shift: expected physical cash = 500.00 + 77.50 = 577.50 baht (57750 satang)
        code, closed = self._req("POST", "/api/shifts/close", {"shift_id": shift_id, "actual_cash_baht": "577.50"})
        self.assertEqual(code, 200)
        self.assertEqual(closed["shift"]["expected_cash_satang"], 57750)
        self.assertEqual(closed["shift"]["variance_satang"], 0)

    def test_promptpay_endpoint_and_insufficient_cash_guard(self) -> None:
        self._req("POST", "/api/products", {"barcode": "885999", "name": "สบู่ก้อน", "price_baht": "18.00", "stock_qty": 5})

        code, qr = self._req("POST", "/api/promptpay-qr", {"amount_satang": 1800})
        self.assertEqual(code, 200)
        self.assertIn("540518.00", qr["payload"])

        code, bad_sale = self._req(
            "POST",
            "/api/checkout",
            {"items": [{"barcode": "885999", "qty": 1}], "payment_method": "CASH", "cash_received_baht": "10.00"},
        )
        self.assertEqual(code, 400)
        self.assertFalse(bad_sale["ok"])

    def test_void_endpoint_restores_inventory_and_excludes_from_shift_cash(self) -> None:
        self._req("POST", "/api/products", {"barcode": "885777", "name": "นมกล่อง", "price_baht": "12.00", "stock_qty": 6})
        _, s_open = self._req("POST", "/api/shifts/open", {"cashier_name": "แคชเชียร์", "opening_cash_baht": "200.00"})
        shift_id = s_open["shift"]["id"]

        _, sale = self._req(
            "POST",
            "/api/checkout",
            {"items": [{"barcode": "885777", "qty": 2}], "payment_method": "CASH", "cash_received_baht": "50.00"},
        )
        receipt_id = sale["receipt"]["receipt_id"]

        code, voided = self._req("POST", "/api/void", {"receipt_id": receipt_id})
        self.assertEqual(code, 200)
        self.assertTrue(voided["ok"])

        _, prod = self._req("GET", "/api/products?barcode=885777")
        self.assertEqual(prod["product"]["stock_qty"], 6)

        _, s_close = self._req("POST", "/api/shifts/close", {"shift_id": shift_id, "actual_cash_baht": "200.00"})
        self.assertEqual(s_close["shift"]["expected_cash_satang"], 20000)
        self.assertEqual(s_close["shift"]["variance_satang"], 0)


if __name__ == "__main__":
    unittest.main()
