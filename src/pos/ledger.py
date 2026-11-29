"""Thread-safe Transactional SQLite POS Ledger Engine with Cash Shift Reconciliation."""

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from src.pos.paths import get_bundle_dir


class PosLedger:
    def __init__(self, db_path: str | Path, schema_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA foreign_keys = ON;")
            self.conn.execute("PRAGMA journal_mode = WAL;")
            if schema_path is None:
                schema_path = get_bundle_dir() / "sql" / "schema.sql"
            self.conn.executescript(Path(schema_path).read_text(encoding="utf-8"))

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def upsert_product(self, barcode: str, name: str, price_satang: int, stock_qty: int) -> int:
        if price_satang < 0 or stock_qty < 0:
            raise ValueError("Price and stock quantity must be non-negative.")
        clean_code = barcode.strip()
        clean_name = name.strip()
        if not clean_code or not clean_name:
            raise ValueError("Barcode and product name cannot be empty.")

        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO products (barcode, name, price_satang, stock_qty)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(barcode) DO UPDATE SET
                    name = excluded.name,
                    price_satang = excluded.price_satang,
                    stock_qty = excluded.stock_qty
                """,
                (clean_code, clean_name, price_satang, stock_qty),
            )
            row = self.conn.execute("SELECT id FROM products WHERE barcode = ?", (clean_code,)).fetchone()
            return int(row["id"])

    def get_product_by_barcode(self, barcode: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT id, barcode, name, price_satang, stock_qty FROM products WHERE barcode = ? AND active = 1",
                (barcode.strip(),),
            ).fetchone()
            return dict(row) if row else None

    def list_products(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, barcode, name, price_satang, stock_qty FROM products WHERE active = 1 ORDER BY name ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_open_shift(self) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM cash_shifts WHERE status = 'OPEN' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def open_shift(self, cashier_name: str, opening_cash_satang: int) -> dict:
        if opening_cash_satang < 0:
            raise ValueError("Opening cash cannot be negative.")
        clean_cashier = cashier_name.strip() or "Cashier"
        with self._lock, self.conn:
            if self.get_open_shift() is not None:
                raise ValueError("A cash shift is already open; close it before opening a new shift.")
            cur = self.conn.execute(
                "INSERT INTO cash_shifts (cashier_name, status, opening_cash_satang) VALUES (?, 'OPEN', ?)",
                (clean_cashier, opening_cash_satang),
            )
            shift_id = int(cur.lastrowid)
            row = self.conn.execute("SELECT * FROM cash_shifts WHERE id = ?", (shift_id,)).fetchone()
            return dict(row)

    def close_shift(self, shift_id: int, actual_cash_satang: int) -> dict:
        if actual_cash_satang < 0:
            raise ValueError("Actual drawer cash cannot be negative.")
        with self._lock, self.conn:
            shift = self.conn.execute("SELECT * FROM cash_shifts WHERE id = ?", (shift_id,)).fetchone()
            if not shift or shift["status"] != "OPEN":
                raise ValueError("Open shift not found.")

            sales_row = self.conn.execute(
                """
                SELECT COALESCE(SUM(total_satang), 0) AS cash_net
                FROM receipts
                WHERE shift_id = ? AND doc_type = 'SALE' AND status = 'PAID' AND payment_method = 'CASH'
                """,
                (shift_id,),
            ).fetchone()
            expected_satang = int(shift["opening_cash_satang"]) + int(sales_row["cash_net"])
            variance_satang = actual_cash_satang - expected_satang

            closed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.conn.execute(
                """
                UPDATE cash_shifts
                SET status = 'CLOSED',
                    expected_cash_satang = ?,
                    actual_cash_satang = ?,
                    variance_satang = ?,
                    closed_at = ?
                WHERE id = ?
                """,
                (expected_satang, actual_cash_satang, variance_satang, closed_at, shift_id),
            )
            updated = self.conn.execute("SELECT * FROM cash_shifts WHERE id = ?", (shift_id,)).fetchone()
            return dict(updated)

    def _next_receipt_no(self, prefix: str = "POS") -> str:
        day_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
        row = self.conn.execute("SELECT COUNT(*) AS cnt FROM receipts").fetchone()
        seq = int(row["cnt"]) + 1
        return f"{prefix}-{day_tag}-{seq:05d}"

    def checkout_sale(
        self,
        cart_lines: list[tuple[str, int]],
        payment_method: str,
        cash_received_satang: int = 0,
    ) -> dict:
        if not cart_lines:
            raise ValueError("Cart cannot be empty.")
        if payment_method not in ("CASH", "PROMPTPAY"):
            raise ValueError(f"Unsupported payment method: {payment_method}")

        with self._lock, self.conn:
            active_shift = self.get_open_shift()
            shift_id = int(active_shift["id"]) if active_shift else None

            resolved_items = []
            total_satang = 0

            for barcode, qty in cart_lines:
                if qty <= 0:
                    raise ValueError("Item quantity must be positive.")
                prod = self.get_product_by_barcode(barcode)
                if not prod:
                    raise ValueError(f"Unknown barcode: {barcode}")
                if prod["stock_qty"] < qty:
                    raise ValueError(f"Insufficient stock for {prod['name']} (have {prod['stock_qty']}, need {qty})")

                self.conn.execute(
                    "UPDATE products SET stock_qty = stock_qty - ? WHERE id = ?",
                    (qty, prod["id"]),
                )
                line_total = prod["price_satang"] * qty
                total_satang += line_total
                resolved_items.append(
                    {
                        "product_id": prod["id"],
                        "barcode": prod["barcode"],
                        "name": prod["name"],
                        "qty": qty,
                        "unit_price_satang": prod["price_satang"],
                        "line_total_satang": line_total,
                    }
                )

            if payment_method == "CASH":
                if cash_received_satang < total_satang:
                    raise ValueError("Insufficient cash received.")
                change_satang = cash_received_satang - total_satang
            else:
                cash_received_satang = total_satang
                change_satang = 0

            receipt_no = self._next_receipt_no("INV")
            cur = self.conn.execute(
                """
                INSERT INTO receipts (
                    receipt_no, shift_id, doc_type, status, payment_method,
                    total_satang, cash_received_satang, change_satang
                ) VALUES (?, ?, 'SALE', 'PAID', ?, ?, ?, ?)
                """,
                (receipt_no, shift_id, payment_method, total_satang, cash_received_satang, change_satang),
            )
            receipt_id = int(cur.lastrowid)

            for item in resolved_items:
                self.conn.execute(
                    """
                    INSERT INTO receipt_items (
                        receipt_id, product_id, product_name_snapshot,
                        qty, unit_price_satang, line_total_satang
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        receipt_id,
                        item["product_id"],
                        item["name"],
                        item["qty"],
                        item["unit_price_satang"],
                        item["line_total_satang"],
                    ),
                )

            return {
                "receipt_id": receipt_id,
                "receipt_no": receipt_no,
                "shift_id": shift_id,
                "payment_method": payment_method,
                "total_satang": total_satang,
                "cash_received_satang": cash_received_satang,
                "change_satang": change_satang,
                "items": resolved_items,
            }

    def void_receipt(self, receipt_id: int) -> dict:
        with self._lock, self.conn:
            orig = self.conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
            if not orig:
                raise ValueError("Receipt not found.")
            if orig["status"] == "VOIDED" or orig["doc_type"] != "SALE":
                raise ValueError("Receipt is already voided or not a sale receipt.")

            items = self.conn.execute(
                "SELECT product_id, qty FROM receipt_items WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchall()

            for it in items:
                self.conn.execute(
                    "UPDATE products SET stock_qty = stock_qty + ? WHERE id = ?",
                    (it["qty"], it["product_id"]),
                )

            self.conn.execute("UPDATE receipts SET status = 'VOIDED' WHERE id = ?", (receipt_id,))
            void_no = self._next_receipt_no("VOID")
            cur = self.conn.execute(
                """
                INSERT INTO receipts (
                    receipt_no, shift_id, doc_type, status, payment_method,
                    total_satang, cash_received_satang, change_satang, ref_receipt_id
                ) VALUES (?, ?, 'VOID_REVERSAL', 'VOIDED', ?, ?, 0, 0, ?)
                """,
                (void_no, orig["shift_id"], orig["payment_method"], orig["total_satang"], receipt_id),
            )
            return {"void_receipt_id": int(cur.lastrowid), "void_receipt_no": void_no}

    def list_recent_receipts(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT id, receipt_no, doc_type, status, payment_method,
                       total_satang, cash_received_satang, change_satang, created_at
                FROM receipts
                ORDER BY id DESC
                LIMIT ?
                """,
                (max(1, min(100, limit)),),
            ).fetchall()
            return [dict(r) for r in rows]

    def daily_summary(self) -> dict:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT
                    COUNT(*) AS paid_count,
                    COALESCE(SUM(total_satang), 0) AS net_sales_satang,
                    COALESCE(SUM(CASE WHEN payment_method = 'CASH' THEN total_satang ELSE 0 END), 0) AS cash_sales_satang,
                    COALESCE(SUM(CASE WHEN payment_method = 'PROMPTPAY' THEN total_satang ELSE 0 END), 0) AS qr_sales_satang
                FROM receipts
                WHERE doc_type = 'SALE' AND status = 'PAID'
                """
            ).fetchone()
            return dict(row)

    def get_settings(self, defaults: dict[str, str] | None = None) -> dict[str, str]:
        out = dict(defaults or {})
        with self._lock:
            rows = self.conn.execute("SELECT key, value FROM store_settings").fetchall()
            for r in rows:
                out[r["key"]] = r["value"]
        return out

    def update_settings(self, mapping: dict[str, str]) -> dict[str, str]:
        with self._lock, self.conn:
            for k, v in mapping.items():
                self.conn.execute(
                    "INSERT INTO store_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (str(k).strip(), str(v).strip()),
                )
        return self.get_settings()

    def import_products_csv(self, csv_text: str) -> int:
        import csv
        import io
        from src.pos.money import baht_to_satang

        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        count = 0
        for row in reader:
            code = (row.get("barcode") or "").strip()
            name = (row.get("name") or "").strip()
            price_str = (row.get("price_baht") or "").strip()
            stock_str = (row.get("stock_qty") or "0").strip()
            if not code or not name or not price_str:
                continue
            self.upsert_product(code, name, baht_to_satang(price_str), int(stock_str))
            count += 1
        return count

    def export_products_csv(self) -> str:
        import csv
        import io
        from src.pos.money import format_baht

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["barcode", "name", "price_baht", "stock_qty"])
        for p in self.list_products():
            writer.writerow([
                p["barcode"],
                p["name"],
                format_baht(p["price_satang"]).replace(",", ""),
                p["stock_qty"],
            ])
        return buf.getvalue()

from src.pos.v11_ext import install_v11_extensions as _install_v11
_install_v11(PosLedger)

from src.pos.admin_ops import install_admin_and_trend_extensions as _install_admin
_install_admin(PosLedger)
