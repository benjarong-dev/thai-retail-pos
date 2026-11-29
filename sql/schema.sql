PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    price_satang INTEGER NOT NULL CHECK (price_satang >= 0),
    stock_qty INTEGER NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS cash_shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cashier_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'CLOSED')),
    opening_cash_satang INTEGER NOT NULL CHECK (opening_cash_satang >= 0),
    expected_cash_satang INTEGER,
    actual_cash_satang INTEGER,
    variance_satang INTEGER,
    opened_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT NOT NULL UNIQUE,
    shift_id INTEGER REFERENCES cash_shifts(id),
    doc_type TEXT NOT NULL CHECK (doc_type IN ('SALE', 'VOID_REVERSAL')),
    status TEXT NOT NULL CHECK (status IN ('PAID', 'VOIDED')),
    payment_method TEXT NOT NULL CHECK (payment_method IN ('CASH', 'PROMPTPAY')),
    total_satang INTEGER NOT NULL CHECK (total_satang >= 0),
    cash_received_satang INTEGER NOT NULL CHECK (cash_received_satang >= 0),
    change_satang INTEGER NOT NULL CHECK (change_satang >= 0),
    ref_receipt_id INTEGER REFERENCES receipts(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS receipt_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL REFERENCES receipts(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    product_name_snapshot TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK (qty > 0),
    unit_price_satang INTEGER NOT NULL CHECK (unit_price_satang >= 0),
    line_total_satang INTEGER NOT NULL CHECK (line_total_satang >= 0)
);

CREATE INDEX IF NOT EXISTS idx_products_barcode ON products(barcode);
CREATE INDEX IF NOT EXISTS idx_receipts_created_at ON receipts(created_at);
CREATE INDEX IF NOT EXISTS idx_receipts_shift_id ON receipts(shift_id);

CREATE TABLE IF NOT EXISTS store_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
