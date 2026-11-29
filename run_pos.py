#!/usr/bin/env python3
"""CLI & Standalone Desktop Executable Launcher for Open-Source Thai Retail POS (v1.0.0)."""

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger
from src.pos.money import baht_to_satang
from src.pos.paths import get_app_data_dir, is_frozen_exe

DEMO_ITEMS = [
    ("8850999320007", "น้ำดื่มคริสตัล 600ml", "10.00", 48, "เครื่องดื่ม", "6.50", 12),
    ("8851959132012", "โค้กกระป๋อง 325ml", "16.00", 36, "เครื่องดื่ม", "11.50", 12),
    ("8851123212014", "กาแฟเบอร์ดี้ โรบัสต้า", "17.00", 30, "เครื่องดื่ม", "12.25", 10),
    ("8850100011118", "มาม่าต้มยำกุ้ง", "7.00", 60, "อาหารแห้ง", "5.25", 15),
    ("8850124003850", "นมสดเมจิ 200ml", "12.50", 24, "นม/ของสด", "9.25", 8),
    ("8850006324103", "ไข่ไก่สดแพ็ก 10 ฟอง", "48.00", 4, "นม/ของสด", "39.00", 5),
    ("8850228000120", "น้ำปลาแท้ทิพรส 700ml", "32.00", 18, "เครื่องปรุง", "24.50", 6),
    ("8850029010106", "สบู่ลักส์ก้อนชมพู", "18.50", 20, "ของใช้", "13.00", 6),
    ("QUICK-ICE", "น้ำแข็งหลอด (ตักใส่ถุง)", "10.00", 50, "ขายด่วน", "4.00", 10),
]


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    default_db = str(get_app_data_dir() / "pos_store.sqlite3")
    parser = argparse.ArgumentParser(description="Thai Retail POS Local Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address")
    parser.add_argument("--port", type=int, default=8090, help="HTTP port")
    parser.add_argument("--db", default=default_db, help="SQLite database file path")
    parser.add_argument("--shop-name", default="ร้านชำชุมชน (Open-Source POS)", help="Default store title")
    parser.add_argument("--promptpay", default="0812345678", help="Default PromptPay ID")
    parser.add_argument("--printer-lan", default="", help="Optional thermal printer IP:PORT")
    parser.add_argument("--printer-device", default="", help="Optional USB device path")
    parser.add_argument("--seed-demo", action="store_true", help="Seed sample products if empty")
    parser.add_argument("--open-browser", action="store_true", help="Open cashier UI in default browser")
    parser.add_argument("--no-browser", action="store_true", help="Suppress auto browser launch in .exe mode")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    should_open = (args.open_browser or is_frozen_exe()) and not args.no_browser

    if _is_port_in_use(args.host, args.port):
        print(f"POS server is already running at {url} — opening browser...")
        if should_open:
            webbrowser.open(url)
        return

    db_path = Path(args.db)
    first_time_db = not db_path.exists()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = PosLedger(db_path)

    existing = {p["barcode"]: p for p in ledger.list_products()}
    if (args.seed_demo or (is_frozen_exe() and first_time_db)) and len(existing) == 0:
        for code, name, price, qty, cat, cost, rop in DEMO_ITEMS:
            ledger.upsert_product(
                code,
                name,
                baht_to_satang(price),
                qty,
                category=cat,
                cost_satang=baht_to_satang(cost),
                reorder_point=rop,
            )
        print(f"Initialized {len(DEMO_ITEMS)} starter products in {db_path}")
    elif args.seed_demo:
        # Backfill V1.1 category/cost metadata onto existing V1.0 starter items without resetting stock
        for code, name, price, qty, cat, cost, rop in DEMO_ITEMS:
            cur = existing.get(code)
            if cur and cur.get("category") == "ทั่วไป" and int(cur.get("cost_satang", 0)) == 0:
                ledger.upsert_product(
                    code,
                    cur["name"],
                    cur["price_satang"],
                    cur["stock_qty"],
                    category=cat,
                    cost_satang=baht_to_satang(cost),
                    reorder_point=rop,
                )

    printer_cfg = None
    if args.printer_lan:
        host_part, _, port_part = args.printer_lan.partition(":")
        printer_cfg = {"mode": "lan", "host": host_part, "port": int(port_part or "9100")}
    elif args.printer_device:
        printer_cfg = {"mode": "device", "path": args.printer_device}

    server = create_pos_http_server(
        args.host,
        args.port,
        ledger,
        shop_name=args.shop_name,
        promptpay_id=args.promptpay,
        printer_target=printer_cfg,
    )
    print("=" * 56)
    print(f"Thai Retail POS v1.0.0 ACTIVE : {url}")
    print(f"Customer 2nd Display URL      : {url}/customer.html")
    print(f"Persistent Database File      : {db_path}")
    print("Keep this window open while selling. Press Ctrl+C to close.")
    print("=" * 56)

    if should_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Shutting down POS server cleanly...")
    finally:
        server.server_close()
        ledger.close()


if __name__ == "__main__":
    main()
