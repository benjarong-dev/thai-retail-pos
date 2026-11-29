"""Manager PIN (PBKDF2-SHA256), Validated Hot ZIP Restore & 1d/7d/30d Profit Trends (v1.0.0)."""

import hashlib
import hmac
import io
import os
import re
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from src.pos.media import (
    MAX_IMAGE_BYTES,
    MAX_ZIP_TOTAL_BYTES,
    SUPPORTED_EXTS,
    detect_raster_image_type,
    safe_barcode_stem,
    save_product_image_bytes,
)

PBKDF2_ITERATIONS = 120_000
PIN_PATTERN = re.compile(r"^\d{4,8}$")


def hash_manager_pin(pin: str, salt_hex: str | None = None) -> tuple[str, str]:
    clean_pin = str(pin or "").strip()
    if not PIN_PATTERN.match(clean_pin):
        raise ValueError("Manager PIN must be 4 to 8 digits")
    salt_bytes = os.urandom(16) if salt_hex is None else bytes.fromhex(salt_hex)
    derived = hashlib.pbkdf2_hmac("sha256", clean_pin.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS)
    return salt_bytes.hex(), derived.hex()


def verify_manager_pin(candidate_pin: str, salt_hex: str, expected_hash_hex: str) -> bool:
    clean_pin = str(candidate_pin or "").strip()
    if not PIN_PATTERN.match(clean_pin) or not salt_hex or not expected_hash_hex:
        return False
    try:
        _, calc_hex = hash_manager_pin(clean_pin, salt_hex=salt_hex)
    except ValueError:
        return False
    return hmac.compare_digest(calc_hex, expected_hash_hex)


def unpack_and_verify_restore_zip(zip_bytes: bytes) -> tuple[bytes, list[tuple[str, bytes]]]:
    if not zip_bytes:
        raise ValueError("Empty restore ZIP archive")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid or corrupted ZIP file") from exc

    sqlite_bytes: bytes | None = None
    images: list[tuple[str, bytes]] = []
    total_size = 0

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/")
            if "__MACOSX" in norm or ".." in norm.split("/"):
                continue
            total_size += info.file_size
            if total_size > MAX_ZIP_TOTAL_BYTES:
                raise ValueError("Restore archive exceeds 100MB safety limit")

            if norm == "pos_store.sqlite3" or ("/" not in norm and norm.endswith(".sqlite3")):
                sqlite_bytes = zf.read(info)
            elif norm.startswith("images/"):
                base = norm.rsplit("/", 1)[-1]
                dot = base.rfind(".")
                if base.startswith(".") or dot <= 0 or base[dot:].lower() not in SUPPORTED_EXTS:
                    continue
                if info.file_size > MAX_IMAGE_BYTES:
                    raise ValueError(f"Image {base} exceeds 2MB limit")
                raw_img = zf.read(info)
                detect_raster_image_type(raw_img)
                images.append((safe_barcode_stem(base[:dot]), raw_img))

    if not sqlite_bytes or not sqlite_bytes.startswith(b"SQLite format 3\x00"):
        raise ValueError("Archive does not contain a valid SQLite database")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        chk = Path(tmp) / "verify.sqlite3"
        chk.write_bytes(sqlite_bytes)
        conn = sqlite3.connect(str(chk))
        try:
            ok = conn.execute("PRAGMA integrity_check;").fetchone()
            if not ok or str(ok[0]).lower() != "ok":
                raise ValueError("SQLite integrity check failed")
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'").fetchone():
                raise ValueError("Database is missing required POS tables")
        finally:
            conn.close()

    return sqlite_bytes, images


def install_admin_and_trend_extensions(cls: type) -> None:
    if getattr(cls, "_admin_installed", False):
        return

    def public_get_settings(self, defaults: dict[str, str] | None = None) -> dict[str, str]:
        out = dict(defaults or {})
        with self._lock:
            for r in self.conn.execute("SELECT key, value FROM store_settings").fetchall():
                if not str(r["key"]).startswith("_"):
                    out[r["key"]] = r["value"]
        return out

    def is_pin_enabled(self) -> bool:
        with self._lock:
            kv = {
                r["key"]: r["value"]
                for r in self.conn.execute(
                    "SELECT key, value FROM store_settings WHERE key IN ('_pin_salt', '_pin_hash')"
                ).fetchall()
            }
        return bool(kv.get("_pin_salt") and kv.get("_pin_hash"))

    def set_manager_pin(self, new_pin: str) -> None:
        salt_hex, hash_hex = hash_manager_pin(new_pin)
        with self._lock, self.conn:
            for k, v in (("_pin_salt", salt_hex), ("_pin_hash", hash_hex)):
                self.conn.execute(
                    "INSERT INTO store_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )

    def clear_manager_pin(self) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM store_settings WHERE key IN ('_pin_salt', '_pin_hash')")

    def check_manager_pin(self, candidate_pin: str | None) -> bool:
        with self._lock:
            kv = {
                r["key"]: r["value"]
                for r in self.conn.execute(
                    "SELECT key, value FROM store_settings WHERE key IN ('_pin_salt', '_pin_hash')"
                ).fetchall()
            }
        if not kv.get("_pin_salt") or not kv.get("_pin_hash"):
            return True
        return verify_manager_pin(str(candidate_pin or ""), kv["_pin_salt"], kv["_pin_hash"])

    def profit_analytics_window(self, days: int = 1) -> dict:
        window = max(1, min(int(days), 365))
        end_dt = datetime.now().date()
        start_dt = end_dt - timedelta(days=window - 1)
        s_str, e_str = start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")

        with self._lock:
            totals = self.conn.execute(
                """
                SELECT COALESCE(SUM(qty * unit_price_satang), 0) AS rev,
                       COALESCE(SUM(qty * unit_cost_satang), 0) AS cost
                FROM receipt_cost_snapshots
                WHERE sold_date >= ? AND sold_date <= ? AND voided = 0
                """,
                (s_str, e_str),
            ).fetchone()
            cat_rows = self.conn.execute(
                """
                SELECT category,
                       COALESCE(SUM(qty), 0) AS units_sold,
                       COALESCE(SUM(qty * unit_price_satang), 0) AS revenue_satang,
                       COALESCE(SUM(qty * unit_cost_satang), 0) AS cost_satang
                FROM receipt_cost_snapshots
                WHERE sold_date >= ? AND sold_date <= ? AND voided = 0
                GROUP BY category ORDER BY revenue_satang DESC
                """,
                (s_str, e_str),
            ).fetchall()
            day_rows = self.conn.execute(
                """
                SELECT sold_date,
                       COUNT(DISTINCT receipt_id) AS bills,
                       COALESCE(SUM(qty * unit_price_satang), 0) AS revenue_satang,
                       COALESCE(SUM(qty * unit_cost_satang), 0) AS cost_satang
                FROM receipt_cost_snapshots
                WHERE sold_date >= ? AND sold_date <= ? AND voided = 0
                GROUP BY sold_date ORDER BY sold_date ASC
                """,
                (s_str, e_str),
            ).fetchall()
            low_c = self.conn.execute(
                "SELECT COUNT(*) FROM products WHERE active = 1 AND stock_qty <= reorder_point"
            ).fetchone()[0]
            held_c = self.conn.execute("SELECT COUNT(*) FROM held_bills").fetchone()[0]

        rev, cost = int(totals["rev"]), int(totals["cost"])
        profit = rev - cost
        day_map = {r["sold_date"]: r for r in day_rows}
        daily_trend = []
        for i in range(window):
            d_iso = (start_dt + timedelta(days=i)).strftime("%Y-%m-%d")
            hit = day_map.get(d_iso)
            d_rev = int(hit["revenue_satang"]) if hit else 0
            d_cost = int(hit["cost_satang"]) if hit else 0
            daily_trend.append(
                {
                    "date": d_iso,
                    "short_date": d_iso[5:],
                    "bills": int(hit["bills"]) if hit else 0,
                    "revenue_satang": d_rev,
                    "cost_satang": d_cost,
                    "profit_satang": d_rev - d_cost,
                }
            )

        return {
            "period_days": window,
            "start_date": s_str,
            "end_date": e_str,
            "revenue_satang": rev,
            "cost_satang": cost,
            "gross_profit_satang": profit,
            "gross_margin_pct": round((profit / rev) * 100.0, 1) if rev > 0 else 0.0,
            "low_stock_count": int(low_c),
            "held_bills_count": int(held_c),
            "category_breakdown": [
                {
                    "category": r["category"],
                    "units_sold": int(r["units_sold"]),
                    "revenue_satang": int(r["revenue_satang"]),
                    "cost_satang": int(r["cost_satang"]),
                    "profit_satang": int(r["revenue_satang"]) - int(r["cost_satang"]),
                }
                for r in cat_rows
            ],
            "daily_trend": daily_trend,
        }

    def restore_from_backup_zip(self, zip_bytes: bytes) -> dict:
        from src.pos.v11_ext import _ensure_v11_schema, _migrate_legacy_base64_images

        sqlite_bytes, validated_images = unpack_and_verify_restore_zip(zip_bytes)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            src_db = Path(tmp) / "restore_src.sqlite3"
            src_db.write_bytes(sqlite_bytes)
            with self._lock:
                src_conn = sqlite3.connect(str(src_db))
                try:
                    src_conn.backup(self.conn)
                finally:
                    src_conn.close()
                _ensure_v11_schema(self.conn)
                if self.images_dir and self.images_dir.is_dir():
                    for f in self.images_dir.iterdir():
                        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTS:
                            f.unlink()
                for stem, raw_img in validated_images:
                    save_product_image_bytes(self.images_dir, stem, raw_img)
                _migrate_legacy_base64_images(self.conn, self.images_dir)
                p_cnt = self.conn.execute("SELECT COUNT(*) FROM products WHERE active = 1").fetchone()[0]
                r_cnt = self.conn.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
        return {"restored_products": int(p_cnt), "restored_images": len(validated_images), "restored_receipts": int(r_cnt)}

    cls.get_settings = public_get_settings
    cls.is_pin_enabled = is_pin_enabled
    cls.set_manager_pin = set_manager_pin
    cls.clear_manager_pin = clear_manager_pin
    cls.check_manager_pin = check_manager_pin
    cls.profit_analytics = profit_analytics_window
    cls.restore_from_backup_zip = restore_from_backup_zip
    cls._admin_installed = True
