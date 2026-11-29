# Thai Retail POS (v1.0.0) — Zero-Dependency Open-Source Point of Sale

[![Python POS Test Suite](https://github.com/benjarong-dev/thai-retail-pos/actions/workflows/ci.yml/badge.svg)](https://github.com/benjarong-dev/thai-retail-pos/actions/workflows/ci.yml)

A full-featured, local-first **Point of Sale (POS)** system engineered for Thai neighborhood retail stores. Built purely with the **Python 3 standard library**, **SQLite (WAL ACID transactions)**, and **Vanilla ES Modules** — zero external runtime dependencies, verified by **36 automated unit & integration tests**.

![Cashier Terminal UI](./assets/cashier-terminal.png)

## Core Capabilities (v1.0.0)

- **Touchscreen Kiosk & On-Screen Numpad:** Built-in 48px touch numeric keypad for keyboardless cash/barcode entry, enlarged 40–54px touch controls, anti-double-tap zoom protection, and 1-tap Fullscreen Kiosk mode (supports LAN tablets via `--host 0.0.0.0`).
- **Exact Integer-Satang Accounting & Gross Profit Analytics:** Computes all sales, unit costs, and gross margins in integer satang (`1950` = `19.50 THB`) with offline SVG category revenue/profit charts.
- **Real Barcode-Mapped Product Photos & Categories:** Supports crisp 400×400 product photos stored in `data/images/<barcode>.jpg` (with HTTP `ETag` caching), live webcam capture, bulk `.zip` photo import, and instant category/low-stock filtering.
- **ACID Inventory, Hold Bills & Void Audit:** Atomic stock deduction per checkout, park/recall carts (`F6` Hold Bill), reorder-point low-stock alerts, and append-only `VOID_REVERSAL` records.
- **Cashier Shift Reconciliation & 1-Click Full ZIP Backup:** Tracks drawer float variance at shift close and bundles a hot SQLite online backup together with all product photos into a single `.zip` archive.
- **Native ESC/POS Thermal Printing & 100% Offline PromptPay QR:** Generates raw `CP874` Thai 32-column thermal byte streams with RJ11 cash-drawer kick pulses, plus local `CRC-16/CCITT-FALSE` ISO/IEC 18004 QR rendering synced to a 2nd customer screen.

![Offline PromptPay QR](./assets/promptpay-qr-modal.png)

## Standalone Desktop Download (No Python Required)

Pre-built single-file executables (`v1.0.0`) for **Windows 10/11 (`.exe`)** and **Linux (`x86_64`)** are compiled automatically via GitHub Actions:

1. Download **`ThaiRetailPOS-Windows-x64.exe`** from the [**v1.0.0 GitHub Release**](https://github.com/benjarong-dev/thai-retail-pos/releases/tag/v1.0.0).
2. Place the `.exe` in a dedicated folder (e.g. `D:\ThaiRetailPOS\`) and double-click to launch.
3. All store inventory, receipts, settings, and product photos are saved permanently inside `data/` next to the executable.

## Quick Start (From Source)

```bash
python3 -m unittest discover -s tests -v
python3 run_pos.py --port 8090 --seed-demo --open-browser
```

## Compliance Note

This open-source software issues standard retail sales receipts suitable for non-VAT community stores. VAT-registered merchants requiring abbreviated tax invoices under Thai Revenue Department regulations must configure their 13-digit Tax ID, terminal serial number, and tax-inclusive calculation fields accordingly.

## License

MIT License — see `LICENSE`.
