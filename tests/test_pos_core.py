import re
import tempfile
import unittest
from pathlib import Path

from src.pos.escpos import (
    ESC_INIT,
    GS_CUT_PARTIAL,
    build_drawer_kick_bytes,
    format_two_columns,
    render_sale_escpos,
    send_escpos_to_device_file,
    thai_display_width,
)
from src.pos.ledger import PosLedger
from src.pos.money import baht_to_satang, format_baht
from src.pos.promptpay import build_promptpay_payload, crc16_ccitt


class TestThaiRetailPosStep1(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_file = Path(self.tmp.name) / "store.sqlite3"
        self.ledger = PosLedger(self.db_file)
        self.ledger.upsert_product("8850999320007", "น้ำดื่มคริสตัล 600ml", baht_to_satang("10.00"), 24)
        self.ledger.upsert_product("8851959132012", "มาม่าหมูสับ", baht_to_satang("7.50"), 10)

    def tearDown(self) -> None:
        self.ledger.close()
        self.tmp.cleanup()

    def test_satang_math_rejects_binary_float(self) -> None:
        self.assertEqual(baht_to_satang("19.50"), 1950)
        self.assertEqual(format_baht(1950), "19.50")
        with self.assertRaises(TypeError):
            baht_to_satang(19.50)

    def test_atomic_cash_checkout_and_change(self) -> None:
        sale = self.ledger.checkout_sale(
            [("8850999320007", 2), ("8851959132012", 1)],
            payment_method="CASH",
            cash_received_satang=baht_to_satang("100.00"),
        )
        self.assertEqual(sale["total_satang"], 2750)
        self.assertEqual(sale["change_satang"], 7250)
        water = self.ledger.get_product_by_barcode("8850999320007")
        self.assertEqual(water["stock_qty"], 22)

    def test_failed_multi_item_checkout_rolls_back_all_stock(self) -> None:
        with self.assertRaises(ValueError):
            self.ledger.checkout_sale(
                [("8850999320007", 4), ("8851959132012", 99)],
                payment_method="CASH",
                cash_received_satang=baht_to_satang("1000.00"),
            )
        water = self.ledger.get_product_by_barcode("8850999320007")
        self.assertEqual(water["stock_qty"], 24)

    def test_append_only_void_restores_stock_and_blocks_double_void(self) -> None:
        sale = self.ledger.checkout_sale([("8851959132012", 2)], payment_method="PROMPTPAY")
        self.assertEqual(self.ledger.daily_summary()["net_sales_satang"], 1500)

        void_res = self.ledger.void_receipt(sale["receipt_id"])
        self.assertTrue(void_res["void_receipt_no"].startswith("VOID-"))
        self.assertEqual(self.ledger.get_product_by_barcode("8851959132012")["stock_qty"], 10)
        self.assertEqual(self.ledger.daily_summary()["net_sales_satang"], 0)

        with self.assertRaises(ValueError):
            self.ledger.void_receipt(sale["receipt_id"])

    def test_escpos_thai_alignment_drawer_kick_and_cut_bytes(self) -> None:
        self.assertEqual(thai_display_width("น้ำดื่ม"), 4)
        self.assertEqual(thai_display_width("มาม่าหมูสับ"), 8)
        aligned = format_two_columns("2x น้ำดื่ม", "20.00", width=32)
        self.assertEqual(thai_display_width(aligned), 32)

        sale = self.ledger.checkout_sale(
            [("8850999320007", 2)],
            payment_method="CASH",
            cash_received_satang=baht_to_satang("50.00"),
        )
        raw = render_sale_escpos("ร้านชำเบญจรงค์", sale, cols=32, open_drawer=True)
        self.assertTrue(raw.startswith(ESC_INIT))
        self.assertIn(build_drawer_kick_bytes(pin=2), raw)
        self.assertTrue(raw.endswith(GS_CUT_PARTIAL))

        spool = Path(self.tmp.name) / "usb_lp0_mock.bin"
        send_escpos_to_device_file(spool, raw)
        self.assertEqual(spool.read_bytes(), raw)

    def test_offline_promptpay_emvco_qr_and_crc16(self) -> None:
        self.assertEqual(crc16_ccitt(b"123456789"), "29B1")
        qr = build_promptpay_payload("081-234-5678", amount_satang=2750)
        self.assertIn("A000000677010111", qr)
        self.assertIn("540527.50", qr)
        self.assertEqual(qr[-4:], crc16_ccitt(qr[:-4].encode("ascii")))

    def test_repo_contains_zero_secrets_or_home_paths(self) -> None:
        root = Path(__file__).resolve().parents[1]
        pattern = re.compile(r"(ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|/home/[a-zA-Z0-9_-]+)")
        for path in root.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".sql", ".md"} and path.name != "test_pos_core.py":
                self.assertIsNone(pattern.search(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
