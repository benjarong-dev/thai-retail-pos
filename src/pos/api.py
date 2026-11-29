"""Zero-dependency local HTTP REST API, PIN guard, ZIP restore & static UI for Thai Retail POS (v1.0.0)."""

import base64
import json
import mimetypes
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from src.pos.escpos import (
    render_sale_escpos,
    render_sale_text_preview,
    send_escpos_to_device_file,
    send_escpos_to_network,
)
from src.pos.ledger import PosLedger
from src.pos.media import resolve_product_image
from src.pos.money import baht_to_satang, format_baht
from src.pos.paths import get_bundle_dir
from src.pos.promptpay import build_promptpay_payload
from src.pos.qr_svg import render_qr_svg


def create_pos_http_server(
    host: str,
    port: int,
    ledger: PosLedger,
    shop_name: str = "ร้านค้าปลีกชุมชน",
    promptpay_id: str = "0812345678",
    web_dir: Path | None = None,
    printer_target: dict | None = None,
) -> ThreadingHTTPServer:
    if web_dir is None:
        web_dir = get_bundle_dir() / "web"

    current_cfg = ledger.get_settings()
    init_patch = {}
    if "shop_name" not in current_cfg:
        init_patch["shop_name"] = shop_name
    if "promptpay_id" not in current_cfg:
        init_patch["promptpay_id"] = promptpay_id
    if init_patch:
        ledger.update_settings(init_patch)

    def active_config() -> dict[str, str]:
        return ledger.get_settings({"shop_name": shop_name, "promptpay_id": promptpay_id})

    class PosRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_raw_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(length) if length > 0 else b""

        def _read_json(self) -> dict:
            raw = self._read_raw_body()
            return json.loads(raw.decode("utf-8")) if raw else {}

        def _verify_pin_or_403(self, body: dict | None = None) -> bool:
            if not ledger.is_pin_enabled():
                return True
            cand = self.headers.get("X-Manager-Pin") or (str(body.get("manager_pin", "")) if body else "")
            if not ledger.check_manager_pin(cand):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "MANAGER_PIN_REQUIRED"})
                return False
            return True

        def _serve_static(self, req_path: str) -> None:
            rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
            target = (web_dir / rel).resolve()
            if not str(target).startswith(str(web_dir.resolve())) or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "NOT_FOUND"})
                return
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            cfg = active_config()

            try:
                if path == "/api/health":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "version": "1.0.0",
                            "shop_name": cfg["shop_name"],
                            "promptpay_id": cfg["promptpay_id"],
                            "pin_enabled": ledger.is_pin_enabled(),
                            "images_dir": str(ledger.images_dir),
                            "currency": "THB_SATANG",
                        },
                    )
                elif path == "/api/settings":
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "settings": cfg, "pin_enabled": ledger.is_pin_enabled()},
                    )
                elif path.startswith("/api/images/"):
                    raw_barcode = unquote(path[len("/api/images/"):]).strip("/")
                    found = resolve_product_image(ledger.images_dir, raw_barcode)
                    if not found:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "IMAGE_NOT_FOUND"})
                        return
                    img_path, mime, mtime_ns = found
                    st = img_path.stat()
                    etag = f'W/"{st.st_size}-{mtime_ns}"'
                    if self.headers.get("If-None-Match") == etag:
                        self.send_response(HTTPStatus.NOT_MODIFIED)
                        self.send_header("ETag", etag)
                        self.end_headers()
                        return
                    img_bytes = img_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(img_bytes)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.send_header("ETag", etag)
                    self.end_headers()
                    self.wfile.write(img_bytes)
                elif path == "/api/backup/full.zip":
                    zip_bytes = ledger.create_full_backup_zip_bytes()
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    fname = f"thai-retail-pos-full-backup-{stamp}.zip"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.send_header("Content-Length", str(len(zip_bytes)))
                    self.end_headers()
                    self.wfile.write(zip_bytes)
                elif path == "/api/backup/sqlite":
                    db_bytes = ledger.create_hot_backup_bytes()
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    fname = f"thai-retail-pos-backup-{stamp}.sqlite3"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/x-sqlite3")
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.send_header("Content-Length", str(len(db_bytes)))
                    self.end_headers()
                    self.wfile.write(db_bytes)
                elif path == "/api/products/export.csv":
                    csv_bytes = ledger.export_products_csv().encode("utf-8-sig")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", 'attachment; filename="products.csv"')
                    self.send_header("Content-Length", str(len(csv_bytes)))
                    self.end_headers()
                    self.wfile.write(csv_bytes)
                elif path == "/api/products":
                    barcode = qs.get("barcode", [None])[0]
                    category = qs.get("category", [None])[0]
                    low_stock = qs.get("low_stock", ["0"])[0] == "1"
                    if barcode:
                        prod = ledger.get_product_by_barcode(barcode)
                        if not prod:
                            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "BARCODE_NOT_FOUND"})
                            return
                        self._send_json(HTTPStatus.OK, {"ok": True, "product": prod})
                    else:
                        prods = ledger.list_products(category=category, low_stock_only=low_stock)
                        self._send_json(HTTPStatus.OK, {"ok": True, "products": prods})
                elif path == "/api/holds":
                    self._send_json(HTTPStatus.OK, {"ok": True, "holds": ledger.list_held_bills()})
                elif path == "/api/analytics":
                    days = int(qs.get("days", ["1"])[0])
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "analytics": ledger.profit_analytics(days=days),
                            "low_stock_items": ledger.list_low_stock_products(),
                        },
                    )
                elif path == "/api/status":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "pin_enabled": ledger.is_pin_enabled(),
                            "open_shift": ledger.get_open_shift(),
                            "summary": ledger.daily_summary(),
                            "recent_receipts": ledger.list_recent_receipts(15),
                            "holds": ledger.list_held_bills(),
                        },
                    )
                else:
                    self._serve_static(path)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            cfg = active_config()
            try:
                if path == "/api/images/import-zip":
                    ctype = (self.headers.get("Content-Type") or "").lower()
                    if "application/json" in ctype:
                        body = self._read_json()
                        zip_bytes = base64.b64decode(str(body.get("zip_base64", "")))
                    else:
                        zip_bytes = self._read_raw_body()
                    res = ledger.import_product_images_zip(zip_bytes)
                    self._send_json(HTTPStatus.OK, {"ok": True, **res})
                    return

                if path == "/api/restore/zip":
                    ctype = (self.headers.get("Content-Type") or "").lower()
                    if "application/json" in ctype:
                        body = self._read_json()
                        if not self._verify_pin_or_403(body):
                            return
                        zip_bytes = base64.b64decode(str(body.get("zip_base64", "")))
                    else:
                        if not self._verify_pin_or_403(None):
                            return
                        zip_bytes = self._read_raw_body()
                    res = ledger.restore_from_backup_zip(zip_bytes)
                    self._send_json(HTTPStatus.OK, {"ok": True, **res})
                    return

                body = self._read_json()

                if path == "/api/settings":
                    if not self._verify_pin_or_403(body):
                        return
                    new_shop = str(body.get("shop_name") or cfg["shop_name"]).strip()
                    new_pp = str(body.get("promptpay_id") or cfg["promptpay_id"]).strip()
                    build_promptpay_payload(new_pp, amount_satang=100)
                    updated = ledger.update_settings({"shop_name": new_shop, "promptpay_id": new_pp})
                    if body.get("clear_manager_pin"):
                        ledger.clear_manager_pin()
                    elif body.get("new_manager_pin") and str(body["new_manager_pin"]).strip():
                        ledger.set_manager_pin(str(body["new_manager_pin"]).strip())
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "settings": updated, "pin_enabled": ledger.is_pin_enabled()},
                    )

                elif path == "/api/products/import-csv":
                    count = ledger.import_products_csv(str(body.get("csv_text", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True, "imported_count": count})

                elif path == "/api/products":
                    price_satang = (
                        int(body["price_satang"])
                        if "price_satang" in body
                        else baht_to_satang(str(body["price_baht"]))
                    )
                    cost_satang = None
                    if "cost_satang" in body:
                        cost_satang = int(body["cost_satang"])
                    elif "cost_baht" in body and str(body["cost_baht"]).strip() != "":
                        cost_satang = baht_to_satang(str(body["cost_baht"]))

                    rop = (
                        int(body["reorder_point"])
                        if "reorder_point" in body and str(body["reorder_point"]).strip() != ""
                        else None
                    )
                    cat = str(body["category"]).strip() if "category" in body else None
                    img = str(body["image_data"]) if "image_data" in body else None
                    clear_img = bool(body.get("clear_image", False))

                    pid = ledger.upsert_product(
                        barcode=str(body["barcode"]),
                        name=str(body["name"]),
                        price_satang=price_satang,
                        stock_qty=int(body["stock_qty"]),
                        category=cat,
                        cost_satang=cost_satang,
                        reorder_point=rop,
                        image_data=img,
                        clear_image=clear_img,
                    )
                    self._send_json(HTTPStatus.CREATED, {"ok": True, "product_id": pid})

                elif path == "/api/holds":
                    held = ledger.hold_bill(body.get("items") or [], note=str(body.get("note", "")))
                    self._send_json(HTTPStatus.CREATED, {"ok": True, "hold": held})

                elif path == "/api/holds/pop":
                    recalled = ledger.pop_held_bill(int(body["hold_id"]))
                    self._send_json(HTTPStatus.OK, {"ok": True, "hold": recalled})

                elif path == "/api/holds/delete":
                    deleted = ledger.delete_held_bill(int(body["hold_id"]))
                    self._send_json(HTTPStatus.OK, {"ok": True, "deleted": deleted})

                elif path == "/api/shifts/open":
                    opening_satang = baht_to_satang(str(body.get("opening_cash_baht", "0")))
                    shift = ledger.open_shift(str(body.get("cashier_name", "Cashier")), opening_satang)
                    self._send_json(HTTPStatus.CREATED, {"ok": True, "shift": shift})

                elif path == "/api/shifts/close":
                    actual_satang = baht_to_satang(str(body["actual_cash_baht"]))
                    closed = ledger.close_shift(int(body["shift_id"]), actual_satang)
                    self._send_json(HTTPStatus.OK, {"ok": True, "shift": closed})

                elif path == "/api/promptpay-qr":
                    amount_satang = int(body["amount_satang"])
                    target = str(body.get("target_id") or cfg["promptpay_id"])
                    payload = build_promptpay_payload(target, amount_satang=amount_satang)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "promptpay_id": target,
                            "payload": payload,
                            "amount_baht": format_baht(amount_satang),
                            "qr_svg": render_qr_svg(payload),
                        },
                    )

                elif path == "/api/checkout":
                    raw_items = body.get("items") or []
                    cart_lines = [(str(it["barcode"]), int(it["qty"])) for it in raw_items]
                    method = str(body.get("payment_method", "CASH")).upper()
                    cash_satang = (
                        int(body["cash_received_satang"])
                        if "cash_received_satang" in body
                        else baht_to_satang(str(body.get("cash_received_baht", "0")))
                    )
                    sale = ledger.checkout_sale(cart_lines, payment_method=method, cash_received_satang=cash_satang)
                    escpos_bytes = render_sale_escpos(cfg["shop_name"], sale, cols=32, open_drawer=(method == "CASH"))

                    printed = False
                    if printer_target:
                        if printer_target.get("mode") == "lan":
                            send_escpos_to_network(
                                printer_target["host"],
                                escpos_bytes,
                                port=int(printer_target.get("port", 9100)),
                            )
                            printed = True
                        elif printer_target.get("mode") == "device":
                            send_escpos_to_device_file(printer_target["path"], escpos_bytes)
                            printed = True

                    self._send_json(
                        HTTPStatus.CREATED,
                        {
                            "ok": True,
                            "receipt": sale,
                            "escpos_hex": escpos_bytes.hex(),
                            "slip_preview": render_sale_text_preview(cfg["shop_name"], sale, cols=32),
                            "printed": printed,
                        },
                    )

                elif path == "/api/void":
                    if not self._verify_pin_or_403(body):
                        return
                    res = ledger.void_receipt(int(body["receipt_id"]))
                    self._send_json(HTTPStatus.OK, {"ok": True, "void": res})

                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "UNKNOWN_ENDPOINT"})

            except (KeyError, ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

    return ThreadingHTTPServer((host, port), PosRequestHandler)
