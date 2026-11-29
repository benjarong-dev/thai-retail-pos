"""V1.1 & V1.2 Retail Extensions: Real Barcode Photo Files, Categories, Margin, Hold Bills & ZIP Backup."""

import csv
import io
import json
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from src.pos.media import (
    build_full_backup_zip,
    delete_product_image,
    import_images_zip,
    resolve_product_image,
    save_product_image_data_uri,
)
from src.pos.money import baht_to_satang, format_baht

V11_EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS held_bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note TEXT NOT NULL DEFAULT '',
    items_json TEXT NOT NULL,
    total_satang INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS receipt_cost_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL,
    barcode TEXT NOT NULL,
    category TEXT NOT NULL,
    qty INTEGER NOT NULL,
    unit_price_satang INTEGER NOT NULL,
    unit_cost_satang INTEGER NOT NULL,
    sold_date TEXT NOT NULL,
    voided INTEGER NOT NULL DEFAULT 0
);
"""


def _ensure_v11_schema(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    migrations = [
        ("category", "ALTER TABLE products ADD COLUMN category TEXT NOT NULL DEFAULT 'ทั่วไป'"),
        ("cost_satang", "ALTER TABLE products ADD COLUMN cost_satang INTEGER NOT NULL DEFAULT 0"),
        ("reorder_point", "ALTER TABLE products ADD COLUMN reorder_point INTEGER NOT NULL DEFAULT 5"),
        ("image_data", "ALTER TABLE products ADD COLUMN image_data TEXT NOT NULL DEFAULT ''"),
    ]
    with conn:
        for col_name, ddl in migrations:
            if col_name not in cols:
                conn.execute(ddl)
        conn.executescript(V11_EXTRA_SCHEMA)


def _migrate_legacy_base64_images(conn: sqlite3.Connection, images_dir: Path | None) -> None:
    if images_dir is None:
        return
    rows = conn.execute(
        "SELECT id, barcode, image_data FROM products WHERE image_data LIKE 'data:image/%'"
    ).fetchall()
    if not rows:
        return
    with conn:
        for r in rows:
            try:
                save_product_image_data_uri(images_dir, r["barcode"], r["image_data"])
                conn.execute("UPDATE products SET image_data = '' WHERE id = ?", (r["id"],))
            except ValueError:
                continue


def _enrich_product_row(row: sqlite3.Row, images_dir: Path | None) -> dict:
    d = dict(row)
    price = int(d.get("price_satang", 0))
    cost = int(d.get("cost_satang", 0))
    stock = int(d.get("stock_qty", 0))
    rop = int(d.get("reorder_point", 5))
    barcode = str(d.get("barcode", ""))

    d["unit_profit_satang"] = price - cost
    d["margin_pct"] = round(((price - cost) / price) * 100.0, 1) if price > 0 else 0.0
    d["is_low_stock"] = stock <= rop

    resolved = resolve_product_image(images_dir, barcode)
    if resolved is not None:
        _path, _mime, mtime_ns = resolved
        d["has_image"] = True
        d["image_url"] = f"/api/images/{quote(barcode, safe='')}?v={mtime_ns // 1_000_000}"
    else:
        d["has_image"] = False
        d["image_url"] = ""
    # Keep JSON catalog lightweight even with thousands of real photos
    d["image_data"] = ""
    return d


def install_v11_extensions(cls: type) -> None:
    if getattr(cls, "_v11_installed", False):
        return

    orig_init = cls.__init__
    orig_upsert = cls.upsert_product
    orig_checkout = cls.checkout_sale
    orig_void = cls.void_receipt
    orig_summary = cls.daily_summary

    def new_init(self, db_path: str | Path = ":memory:", *args, **kwargs) -> None:
        orig_init(self, db_path, *args, **kwargs)
        if str(db_path) == ":memory:":
            self._mem_img_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            self.images_dir = Path(self._mem_img_tmp.name) / "images"
        else:
            self._mem_img_tmp = None
            self.images_dir = Path(db_path).resolve().parent / "images"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            _ensure_v11_schema(self.conn)
            _migrate_legacy_base64_images(self.conn, self.images_dir)

    def new_upsert_product(
        self,
        barcode: str,
        name: str,
        price_satang: int,
        stock_qty: int,
        category: str | None = None,
        cost_satang: int | None = None,
        reorder_point: int | None = None,
        image_data: str | None = None,
        clear_image: bool = False,
    ) -> int:
        clean_code = str(barcode).strip()
        # Validate & store real image file first so invalid files fail atomically before DB mutation
        if clear_image:
            delete_product_image(self.images_dir, clean_code)
        elif image_data is not None and str(image_data).strip() != "":
            save_product_image_data_uri(self.images_dir, clean_code, str(image_data).strip())

        pid = orig_upsert(self, clean_code, name, price_satang, stock_qty)
        updates = []
        params = []
        if category is not None and str(category).strip():
            updates.append("category = ?")
            params.append(str(category).strip())
        if cost_satang is not None:
            if int(cost_satang) < 0:
                raise ValueError("cost_satang must be non-negative")
            updates.append("cost_satang = ?")
            params.append(int(cost_satang))
        if reorder_point is not None:
            if int(reorder_point) < 0:
                raise ValueError("reorder_point must be non-negative")
            updates.append("reorder_point = ?")
            params.append(int(reorder_point))
        if updates:
            params.append(clean_code)
            with self._lock, self.conn:
                self.conn.execute(
                    f"UPDATE products SET {', '.join(updates)} WHERE barcode = ?",
                    tuple(params),
                )
        return pid

    def new_get_product_by_barcode(self, barcode: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT id, barcode, name, price_satang, stock_qty, active,
                       category, cost_satang, reorder_point, image_data
                FROM products
                WHERE barcode = ? AND active = 1
                """,
                (str(barcode).strip(),),
            ).fetchone()
        return _enrich_product_row(row, self.images_dir) if row else None

    def new_list_products(
        self,
        category: str | None = None,
        low_stock_only: bool = False,
    ) -> list[dict]:
        clauses = ["active = 1"]
        params: list = []
        if category and category.strip() and category.strip() != "ทั้งหมด":
            clauses.append("category = ?")
            params.append(category.strip())
        if low_stock_only:
            clauses.append("stock_qty <= reorder_point")
        where_sql = " AND ".join(clauses)
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT id, barcode, name, price_satang, stock_qty, active,
                       category, cost_satang, reorder_point, image_data
                FROM products
                WHERE {where_sql}
                ORDER BY category ASC, name ASC
                """,
                tuple(params),
            ).fetchall()
        return [_enrich_product_row(r, self.images_dir) for r in rows]

    def list_low_stock_products(self) -> list[dict]:
        return new_list_products(self, low_stock_only=True)

    def new_checkout_sale(
        self,
        cart_lines: list[tuple[str, int]],
        payment_method: str = "CASH",
        cash_received_satang: int = 0,
    ) -> dict:
        cost_lookup: dict[str, tuple[int, int, str]] = {}
        with self._lock:
            for code, _qty in cart_lines:
                row = self.conn.execute(
                    "SELECT price_satang, cost_satang, category FROM products WHERE barcode = ?",
                    (str(code).strip(),),
                ).fetchone()
                if row:
                    cost_lookup[str(code).strip()] = (
                        int(row["price_satang"]),
                        int(row["cost_satang"]),
                        str(row["category"] or "ทั่วไป"),
                    )

        sale = orig_checkout(
            self,
            cart_lines,
            payment_method=payment_method,
            cash_received_satang=cash_received_satang,
        )
        rid = int(sale.get("id") if sale.get("id") is not None else sale.get("receipt_id", 0))
        today_str = datetime.now().strftime("%Y-%m-%d")

        total_cost = 0
        with self._lock, self.conn:
            for code, qty in cart_lines:
                clean_code = str(code).strip()
                u_price, u_cost, cat = cost_lookup.get(clean_code, (0, 0, "ทั่วไป"))
                total_cost += u_cost * int(qty)
                self.conn.execute(
                    """
                    INSERT INTO receipt_cost_snapshots
                        (receipt_id, barcode, category, qty, unit_price_satang, unit_cost_satang, sold_date, voided)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (rid, clean_code, cat, int(qty), u_price, u_cost, today_str),
                )

        total_rev = int(sale.get("total_satang", 0))
        sale["total_cost_satang"] = total_cost
        sale["gross_profit_satang"] = total_rev - total_cost
        return sale

    def new_void_receipt(self, receipt_id: int) -> dict:
        res = orig_void(self, receipt_id)
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE receipt_cost_snapshots SET voided = 1 WHERE receipt_id = ?",
                (int(receipt_id),),
            )
        return res

    def hold_bill(self, items: list[dict], note: str = "") -> dict:
        if not items:
            raise ValueError("Cannot hold an empty cart")
        normalized = []
        total_satang = 0
        with self._lock:
            for it in items:
                code = str(it["barcode"]).strip()
                qty = int(it["qty"])
                if qty <= 0:
                    raise ValueError("Held item qty must be positive")
                row = self.conn.execute(
                    "SELECT barcode, name, price_satang FROM products WHERE barcode = ? AND active = 1",
                    (code,),
                ).fetchone()
                if not row:
                    raise ValueError(f"Unknown barcode: {code}")
                total_satang += int(row["price_satang"]) * qty
                normalized.append(
                    {
                        "barcode": row["barcode"],
                        "name": row["name"],
                        "price_satang": int(row["price_satang"]),
                        "qty": qty,
                    }
                )
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            clean_note = str(note or "").strip() or f"พักบิล {datetime.now().strftime('%H:%M')}"
            with self.conn:
                cur = self.conn.execute(
                    "INSERT INTO held_bills (note, items_json, total_satang, created_at) VALUES (?, ?, ?, ?)",
                    (clean_note, json.dumps(normalized, ensure_ascii=False), total_satang, now_iso),
                )
                hid = int(cur.lastrowid)
        return {
            "id": hid,
            "note": clean_note,
            "items": normalized,
            "total_satang": total_satang,
            "created_at": now_iso,
        }

    def list_held_bills(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, note, items_json, total_satang, created_at FROM held_bills ORDER BY id DESC"
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "note": r["note"],
                "items": json.loads(r["items_json"]),
                "total_satang": int(r["total_satang"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def pop_held_bill(self, hold_id: int) -> dict:
        with self._lock, self.conn:
            row = self.conn.execute(
                "SELECT id, note, items_json, total_satang, created_at FROM held_bills WHERE id = ?",
                (int(hold_id),),
            ).fetchone()
            if not row:
                raise ValueError(f"Held bill #{hold_id} not found")
            self.conn.execute("DELETE FROM held_bills WHERE id = ?", (int(hold_id),))
        return {
            "id": int(row["id"]),
            "note": row["note"],
            "items": json.loads(row["items_json"]),
            "total_satang": int(row["total_satang"]),
            "created_at": row["created_at"],
        }

    def delete_held_bill(self, hold_id: int) -> bool:
        with self._lock, self.conn:
            cur = self.conn.execute("DELETE FROM held_bills WHERE id = ?", (int(hold_id),))
            return cur.rowcount > 0

    def profit_analytics(self) -> dict:
        today_str = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            totals = self.conn.execute(
                """
                SELECT
                    COALESCE(SUM(qty * unit_price_satang), 0) AS rev_satang,
                    COALESCE(SUM(qty * unit_cost_satang), 0) AS cost_satang
                FROM receipt_cost_snapshots
                WHERE sold_date = ? AND voided = 0
                """,
                (today_str,),
            ).fetchone()
            cat_rows = self.conn.execute(
                """
                SELECT
                    category,
                    COALESCE(SUM(qty), 0) AS units_sold,
                    COALESCE(SUM(qty * unit_price_satang), 0) AS revenue_satang,
                    COALESCE(SUM(qty * unit_cost_satang), 0) AS cost_satang
                FROM receipt_cost_snapshots
                WHERE sold_date = ? AND voided = 0
                GROUP BY category
                ORDER BY revenue_satang DESC
                """,
                (today_str,),
            ).fetchall()
            low_count = self.conn.execute(
                "SELECT COUNT(*) AS c FROM products WHERE active = 1 AND stock_qty <= reorder_point"
            ).fetchone()["c"]
            held_count = self.conn.execute("SELECT COUNT(*) AS c FROM held_bills").fetchone()["c"]

        rev = int(totals["rev_satang"])
        cost = int(totals["cost_satang"])
        profit = rev - cost
        margin_pct = round((profit / rev) * 100.0, 1) if rev > 0 else 0.0

        breakdown = [
            {
                "category": r["category"],
                "units_sold": int(r["units_sold"]),
                "revenue_satang": int(r["revenue_satang"]),
                "cost_satang": int(r["cost_satang"]),
                "profit_satang": int(r["revenue_satang"]) - int(r["cost_satang"]),
            }
            for r in cat_rows
        ]
        return {
            "revenue_satang": rev,
            "cost_satang": cost,
            "gross_profit_satang": profit,
            "gross_margin_pct": margin_pct,
            "low_stock_count": int(low_count),
            "held_bills_count": int(held_count),
            "category_breakdown": breakdown,
        }

    def new_daily_summary(self) -> dict:
        base = dict(orig_summary(self))
        extra = profit_analytics(self)
        base["total_cost_satang"] = extra["cost_satang"]
        base["gross_profit_satang"] = extra["gross_profit_satang"]
        base["gross_margin_pct"] = extra["gross_margin_pct"]
        base["low_stock_count"] = extra["low_stock_count"]
        base["held_bills_count"] = extra["held_bills_count"]
        base["category_breakdown"] = extra["category_breakdown"]
        return base

    def new_import_products_csv(self, csv_text: str) -> int:
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        count = 0
        for row in reader:
            code = (row.get("barcode") or "").strip()
            name = (row.get("name") or "").strip()
            price_str = (row.get("price_baht") or "").strip()
            stock_str = (row.get("stock_qty") or "0").strip()
            if not code or not name or not price_str:
                continue
            cat = (row.get("category") or "").strip() or None
            cost_raw = (row.get("cost_baht") or "").strip()
            cost_sat = baht_to_satang(cost_raw) if cost_raw else None
            rop_raw = (row.get("reorder_point") or "").strip()
            rop_val = int(rop_raw) if rop_raw else None
            new_upsert_product(
                self,
                code,
                name,
                baht_to_satang(price_str),
                int(stock_str),
                category=cat,
                cost_satang=cost_sat,
                reorder_point=rop_val,
            )
            count += 1
        return count

    def new_export_products_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["barcode", "name", "price_baht", "stock_qty", "category", "cost_baht", "reorder_point"]
        )
        for p in new_list_products(self):
            writer.writerow(
                [
                    p["barcode"],
                    p["name"],
                    format_baht(p["price_satang"]).replace(",", ""),
                    p["stock_qty"],
                    p.get("category", "ทั่วไป"),
                    format_baht(p.get("cost_satang", 0)).replace(",", ""),
                    p.get("reorder_point", 5),
                ]
            )
        return buf.getvalue()

    def create_hot_backup_bytes(self) -> bytes:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            dst_path = Path(tmp) / "pos_hot_backup.sqlite3"
            with self._lock:
                dst_conn = sqlite3.connect(str(dst_path))
                try:
                    self.conn.backup(dst_conn)
                finally:
                    dst_conn.close()
            return dst_path.read_bytes()

    def create_full_backup_zip_bytes(self) -> bytes:
        sqlite_bytes = create_hot_backup_bytes(self)
        return build_full_backup_zip(sqlite_bytes, self.images_dir)

    def import_product_images_zip(self, zip_bytes: bytes) -> dict:
        return import_images_zip(self.images_dir, zip_bytes)

    cls.__init__ = new_init
    cls.upsert_product = new_upsert_product
    cls.get_product_by_barcode = new_get_product_by_barcode
    cls.list_products = new_list_products
    cls.list_low_stock_products = list_low_stock_products
    cls.checkout_sale = new_checkout_sale
    cls.void_receipt = new_void_receipt
    cls.hold_bill = hold_bill
    cls.list_held_bills = list_held_bills
    cls.pop_held_bill = pop_held_bill
    cls.delete_held_bill = delete_held_bill
    cls.profit_analytics = profit_analytics
    cls.daily_summary = new_daily_summary
    cls.import_products_csv = new_import_products_csv
    cls.export_products_csv = new_export_products_csv
    cls.create_hot_backup_bytes = create_hot_backup_bytes
    cls.create_full_backup_zip_bytes = create_full_backup_zip_bytes
    cls.import_product_images_zip = import_product_images_zip
    cls._v11_installed = True
