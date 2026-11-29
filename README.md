# Thai Retail POS — Zero-Dependency Open-Source Point of Sale (Python + SQLite)

[![Python POS Test Suite](https://github.com/benjarong-dev/thai-retail-pos/actions/workflows/ci.yml/badge.svg)](https://github.com/benjarong-dev/thai-retail-pos/actions/workflows/ci.yml)

A lightweight, local-first **Point of Sale (POS)** system engineered specifically for Thai neighborhood retail stores. Built purely with the **Python 3 standard library**, **SQLite (WAL ACID transactions)**, and **Vanilla ES Modules** — zero external runtime dependencies, runs smoothly even on legacy 2-4 GB RAM hardware.

![Cashier Terminal UI](./assets/cashier-terminal.png)

## Engineering Highlights

- **Exact Integer-Satang Accounting:** Eliminates binary floating-point rounding bugs by storing and computing all monetary values in integer satang (`1950` = `19.50 THB`).
- **ACID Inventory & Append-Only Void Audit:** Atomic stock deduction per checkout with automatic rollback on partial stock failure, plus immutable reversal records (`VOID_REVERSAL`) instead of destructive row deletion.
- **Cashier Shift Reconciliation:** Tracks opening drawer float against paid cash sales (excluding QR transfers and voided bills) to compute exact drawer variance at shift close.
- **Native ESC/POS Thermal Printing & RJ11 Drawer Kick:** Generates raw `CP874` Thai thermal byte streams with non-spacing vowel width compensation, partial paper cut, and Pin-2 solenoid pulse (`1B 70 00 19 FA`) over LAN (`:9100`) or Linux USB (`/dev/usb/lp0`).
- **100% Offline EMVCo PromptPay QR & Dual-Screen Sync:** Computes `CRC-16/CCITT-FALSE` payloads and renders ISO/IEC 18004 Reed-Solomon QR SVGs locally, synced live to a secondary customer display via `BroadcastChannel`.

![Offline PromptPay QR](./assets/promptpay-qr-modal.png)


## Standalone Desktop Download (No Python Required)

Pre-built single-file executables for **Windows 10/11 (`.exe`)** and **Linux (`x86_64`)** are automatically compiled and published via GitHub Actions:

1. Download **`ThaiRetailPOS-Windows-x64.exe`** from the [**Latest GitHub Release**](https://github.com/benjarong-dev/thai-retail-pos/releases/latest).
2. Place the `.exe` in any folder (e.g. `D:\ThaiRetailPOS\`) and double-click it.
3. Your browser opens the Cashier Terminal automatically, and all store inventory/receipts are saved permanently inside `data/pos_store.sqlite3` next to the executable.

## Quick Start

```bash
python3 -m unittest discover -s tests -v
python3 run_pos.py --port 8090 --seed-demo
```

- **Cashier Terminal:** `http://127.0.0.1:8090`
- **Customer 2nd Display:** `http://127.0.0.1:8090/customer.html`
- **Direct Thermal Printer Binding (Optional):** add `--printer-lan 192.168.1.200:9100` or `--printer-device /dev/usb/lp0`

## Compliance Note

This open-source software issues standard retail sales receipts suitable for non-VAT community stores. VAT-registered merchants requiring abbreviated tax invoices under Thai Revenue Department regulations must configure their 13-digit Tax ID, terminal serial number, and tax-inclusive calculation fields accordingly.

## License

MIT License — see `LICENSE`.
