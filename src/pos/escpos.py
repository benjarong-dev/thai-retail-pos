"""Pure-Python ESC/POS byte builder with Thai CP874 width alignment & drawer kick."""

import socket
import unicodedata
from pathlib import Path

from src.pos.money import format_baht

ESC_INIT = b"\x1b\x40"
ESC_CODEPAGE_CP874 = b"\x1b\x74\x15"
ESC_ALIGN_LEFT = b"\x1b\x61\x00"
ESC_ALIGN_CENTER = b"\x1b\x61\x01"
ESC_BOLD_ON = b"\x1b\x45\x01"
ESC_BOLD_OFF = b"\x1b\x45\x00"
GS_CUT_PARTIAL = b"\x1d\x56\x42\x00"


def build_drawer_kick_bytes(pin: int = 2, on_ms: int = 50, off_ms: int = 500) -> bytes:
    """Build ESC p m t1 t2 pulse command to kick open RJ11 cash drawer."""
    m = 0x00 if pin == 2 else 0x01
    t1 = max(1, min(255, on_ms // 2))
    t2 = max(1, min(255, off_ms // 2))
    return bytes([0x1B, 0x70, m, t1, t2])


def thai_display_width(text: str) -> int:
    """Count visible monospace columns by ignoring Thai non-spacing vowels/tone marks."""
    return sum(1 for ch in text if unicodedata.category(ch) != "Mn")


def format_two_columns(left: str, right: str, width: int = 32) -> str:
    left_w = thai_display_width(left)
    right_w = thai_display_width(right)
    max_left = max(4, width - right_w - 1)

    if left_w > max_left:
        trimmed = []
        vis = 0
        for ch in left:
            is_mark = unicodedata.category(ch) == "Mn"
            if not is_mark and vis >= max_left - 1:
                break
            trimmed.append(ch)
            if not is_mark:
                vis += 1
        left = "".join(trimmed)
        left_w = thai_display_width(left)

    spaces = max(1, width - left_w - right_w)
    return f"{left}{' ' * spaces}{right}"


class EscPosReceiptBuilder:
    def __init__(self, cols: int = 32) -> None:
        self.cols = cols
        self._buf = bytearray()
        self._buf.extend(ESC_INIT)
        self._buf.extend(ESC_CODEPAGE_CP874)

    def _encode_line(self, text: str) -> bytes:
        return text.encode("cp874", errors="replace") + b"\n"

    def text_center(self, text: str, bold: bool = False) -> "EscPosReceiptBuilder":
        self._buf.extend(ESC_ALIGN_CENTER)
        if bold:
            self._buf.extend(ESC_BOLD_ON)
        self._buf.extend(self._encode_line(text))
        if bold:
            self._buf.extend(ESC_BOLD_OFF)
        self._buf.extend(ESC_ALIGN_LEFT)
        return self

    def divider(self, char: str = "-") -> "EscPosReceiptBuilder":
        self._buf.extend(self._encode_line(char * self.cols))
        return self

    def row(self, left: str, right: str, bold: bool = False) -> "EscPosReceiptBuilder":
        if bold:
            self._buf.extend(ESC_BOLD_ON)
        line = format_two_columns(left, right, self.cols)
        self._buf.extend(self._encode_line(line))
        if bold:
            self._buf.extend(ESC_BOLD_OFF)
        return self

    def kick_drawer(self, pin: int = 2) -> "EscPosReceiptBuilder":
        self._buf.extend(build_drawer_kick_bytes(pin=pin))
        return self

    def feed_and_cut(self, lines: int = 3) -> "EscPosReceiptBuilder":
        self._buf.extend(b"\n" * max(1, lines))
        self._buf.extend(GS_CUT_PARTIAL)
        return self

    def build(self) -> bytes:
        return bytes(self._buf)


def render_sale_escpos(shop_name: str, receipt_data: dict, cols: int = 32, open_drawer: bool = True) -> bytes:
    b = EscPosReceiptBuilder(cols=cols)
    b.text_center(shop_name, bold=True)
    b.text_center(f"เลขที่บิล: {receipt_data['receipt_no']}")
    b.divider()

    for item in receipt_data["items"]:
        label = f"{item['qty']}x {item['name']}"
        price_str = format_baht(item["line_total_satang"])
        b.row(label, price_str)

    b.divider()
    b.row("ยอดสุทธิ (บาท)", format_baht(receipt_data["total_satang"]), bold=True)
    if receipt_data["payment_method"] == "CASH":
        b.row("รับเงินสด", format_baht(receipt_data["cash_received_satang"]))
        b.row("เงินทอน", format_baht(receipt_data["change_satang"]))
        if open_drawer:
            b.kick_drawer(pin=2)
    else:
        b.row("ชำระผ่าน", "PromptPay QR")

    b.divider("=")
    b.text_center("ขอบคุณที่อุดหนุนครับ")
    b.feed_and_cut(3)
    return b.build()


def send_escpos_to_network(host: str, payload: bytes, port: int = 9100, timeout: float = 3.0) -> None:
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(payload)


def send_escpos_to_device_file(device_path: str | Path, payload: bytes) -> None:
    Path(device_path).write_bytes(payload)


def render_sale_text_preview(shop_name: str, receipt_data: dict, cols: int = 32) -> str:
    lines = [
        shop_name.center(cols),
        f"บิล: {receipt_data['receipt_no']}".center(cols),
        "-" * cols,
    ]
    for item in receipt_data["items"]:
        lines.append(format_two_columns(f"{item['qty']}x {item['name']}", format_baht(item["line_total_satang"]), cols))
    lines.append("-" * cols)
    lines.append(format_two_columns("ยอดสุทธิ (บาท)", format_baht(receipt_data["total_satang"]), cols))
    if receipt_data["payment_method"] == "CASH":
        lines.append(format_two_columns("รับเงินสด", format_baht(receipt_data["cash_received_satang"]), cols))
        lines.append(format_two_columns("เงินทอน", format_baht(receipt_data["change_satang"]), cols))
    else:
        lines.append(format_two_columns("ชำระผ่าน", "PromptPay QR", cols))
    lines.append("=" * cols)
    lines.append("ขอบคุณที่อุดหนุนครับ".center(cols))
    return "\n".join(lines)
