"""Offline EMVCo PromptPay QR Payload & CRC-16/CCITT-FALSE generator."""

from src.pos.money import format_baht


def _tlv(tag: str, value: str) -> str:
    return f"{tag}{len(value):02d}{value}"


def crc16_ccitt(data: bytes) -> str:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def build_promptpay_payload(target_id: str, amount_satang: int | None = None) -> str:
    digits = "".join(ch for ch in target_id if ch.isdigit())
    if len(digits) == 10 and digits.startswith("0"):
        aid_sub = _tlv("01", f"0066{digits[1:]}")
    elif len(digits) == 13:
        aid_sub = _tlv("02", digits)
    else:
        raise ValueError("PromptPay target must be a 10-digit Thai mobile number or 13-digit Tax/Citizen ID.")

    merchant_info = _tlv("00", "A000000677010111") + aid_sub
    poi_method = "12" if (amount_satang is not None and amount_satang > 0) else "11"

    fields = [
        _tlv("00", "01"),
        _tlv("01", poi_method),
        _tlv("29", merchant_info),
        _tlv("53", "764"),
    ]
    if amount_satang is not None and amount_satang > 0:
        raw_baht = format_baht(amount_satang).replace(",", "")
        fields.append(_tlv("54", raw_baht))

    fields.append(_tlv("58", "TH"))
    body = "".join(fields) + "6304"
    checksum = crc16_ccitt(body.encode("ascii"))
    return body + checksum
