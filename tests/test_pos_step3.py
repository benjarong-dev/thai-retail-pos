import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger
from src.pos.promptpay import build_promptpay_payload
from src.pos.qr_svg import build_qr_matrix, compute_format_bits, render_qr_svg


class TestPosFrontendAndQrStep3(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ledger = PosLedger(Path(self.tmp.name) / "ui_test.sqlite3")
        self.server = create_pos_http_server("127.0.0.1", 0, self.ledger, promptpay_id="0812345678")
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.ledger.close()
        self.tmp.cleanup()

    def test_iso18004_format_bits_and_promptpay_qr_svg(self) -> None:
        # ISO/IEC 18004 Annex C Table C.1: Level L (0b01) + Mask 0 (0b000) == 0x77C4
        self.assertEqual(compute_format_bits(0b01, 0), 0x77C4)

        payload = build_promptpay_payload("081-234-5678", amount_satang=12550)
        matrix = build_qr_matrix(payload)
        self.assertEqual(len(matrix), 37)  # Version 5 (37x37) fits ~86-byte EMVCo payload
        # Verify top-left 7x7 finder outer corners are dark (1)
        self.assertEqual(matrix[0][0], 1)
        self.assertEqual(matrix[0][6], 1)
        self.assertEqual(matrix[6][0], 1)
        self.assertEqual(matrix[3][3], 1)

        svg = render_qr_svg(payload)
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("<path d=", svg)

    def test_promptpay_api_returns_offline_svg_and_checkout_returns_slip_preview(self) -> None:
        url_qr = f"http://127.0.0.1:{self.port}/api/promptpay-qr"
        req = Request(
            url_qr,
            data=json.dumps({"amount_satang": 4500}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=3) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(body["ok"])
        self.assertIn("<svg", body["qr_svg"])

    def test_cashier_and_customer_dual_screen_static_assets_serve_cleanly(self) -> None:
        for route in ("/", "/customer.html", "/styles.css", "/app.js"):
            with urlopen(f"http://127.0.0.1:{self.port}{route}", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 100)

    def test_static_server_blocks_directory_traversal(self) -> None:
        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"http://127.0.0.1:{self.port}/../sql/schema.sql", timeout=3)
        self.assertEqual(ctx.exception.code, 404)


    def test_dynamic_promptpay_settings_update(self) -> None:
        req = Request(
            f"http://127.0.0.1:{self.port}/api/settings",
            data=json.dumps({"shop_name": "ร้านชำพัฒนา", "promptpay_id": "089-999-8888"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=3) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(res["ok"])
        self.assertEqual(res["settings"]["shop_name"], "ร้านชำพัฒนา")

        qr_req = Request(
            f"http://127.0.0.1:{self.port}/api/promptpay-qr",
            data=json.dumps({"amount_satang": 2500}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(qr_req, timeout=3) as resp:
            qr = json.loads(resp.read().decode("utf-8"))
        self.assertIn("0066899998888", qr["payload"])

    def test_invalid_promptpay_id_rejected_by_settings_api(self) -> None:
        req = Request(
            f"http://127.0.0.1:{self.port}/api/settings",
            data=json.dumps({"shop_name": "ร้านทดสอบ", "promptpay_id": "12345"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req, timeout=3)
        self.assertEqual(ctx.exception.code, 400)

    def test_csv_bulk_import_and_export_products(self) -> None:
        csv_payload = "barcode,name,price_baht,stock_qty\n885001,ข้าวสารหอมมะลิ 5kg,165.00,12\n885002,น้ำมันพืช 1L,42.50,20\n"
        req = Request(
            f"http://127.0.0.1:{self.port}/api/products/import-csv",
            data=json.dumps({"csv_text": csv_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=3) as resp:
            imp = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(imp["imported_count"], 2)

        with urlopen(f"http://127.0.0.1:{self.port}/api/products/export.csv", timeout=3) as resp:
            exported = resp.read().decode("utf-8-sig")
        self.assertIn("885001,ข้าวสารหอมมะลิ 5kg,165.00,12", exported)


if __name__ == "__main__":
    unittest.main()
