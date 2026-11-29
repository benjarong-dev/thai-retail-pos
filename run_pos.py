#!/usr/bin/env python3
"""CLI Launcher for Open-Source Thai Retail POS."""

import argparse
from pathlib import Path

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger
from src.pos.money import baht_to_satang

DEMO_ITEMS = [
    ("8850999320007", "น้ำดื่มคริสตัล 600ml", "10.00", 48),
    ("8851959132012", "โค้กกระป๋อง 325ml", "16.00", 36),
    ("8850100011118", "มาม่าต้มยำกุ้ง", "7.00", 60),
    ("8850124003850", "นมสดเมจิ 200ml", "12.50", 24),
    ("8850006324103", "ไข่ไก่สดแพ็ก 10 ฟอง", "48.00", 15),
    ("8850228000120", "น้ำปลาแท้ทิพรส 700ml", "32.00", 18),
    ("8851123212014", "กาแฟเบอร์ดี้ โรบัสต้า", "17.00", 30),
    ("8850029010106", "สบู่ลักส์ก้อนชมพู", "18.50", 20),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Thai Retail POS Local Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8090, help="HTTP port (default: 8090)")
    parser.add_argument("--db", default="data/pos_store.sqlite3", help="SQLite database file path")
    parser.add_argument("--shop-name", default="ร้านชำชุมชน (Open-Source POS)", help="Store header on receipts")
    parser.add_argument("--promptpay", default="0812345678", help="10-digit mobile or 13-digit Tax ID")
    parser.add_argument("--printer-lan", default="", help="Optional thermal printer IP:PORT (e.g. 192.168.1.200:9100)")
    parser.add_argument("--printer-device", default="", help="Optional USB device path (e.g. /dev/usb/lp0)")
    parser.add_argument("--seed-demo", action="store_true", help="Seed 8 sample Thai retail products if empty")
    args = parser.parse_args()

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = PosLedger(db_path)

    if args.seed_demo and len(ledger.list_products()) == 0:
        for code, name, price, qty in DEMO_ITEMS:
            ledger.upsert_product(code, name, baht_to_satang(price), qty)
        print(f"Seeded {len(DEMO_ITEMS)} sample products into {db_path}")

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
    print(f"Thai Retail POS running at http://{args.host}:{args.port}")
    print(f"Customer 2nd Screen URL : http://{args.host}:{args.port}/customer.html")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down POS server cleanly...")
    finally:
        server.server_close()
        ledger.close()


if __name__ == "__main__":
    main()
