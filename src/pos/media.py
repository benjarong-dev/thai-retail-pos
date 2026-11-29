"""Zero-dependency real product photo storage, ZIP bulk importer & full store backup (v1.0.0)."""

import base64
import binascii
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024
SUPPORTED_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def safe_barcode_stem(barcode: str) -> str:
    raw = str(barcode or "").strip()
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", raw)
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("Invalid barcode for image storage")
    return cleaned[:80]


def detect_raster_image_type(data: bytes) -> tuple[str, str]:
    if not data:
        raise ValueError("Empty image payload")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds 2MB limit")
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png", "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    raise ValueError("Unsupported or unsafe image format (only real JPG, PNG, WebP allowed)")


def decode_data_uri(data_uri: str) -> bytes:
    text = str(data_uri or "").strip()
    if not text.startswith("data:image/") or ";base64," not in text:
        raise ValueError("Invalid image data URI")
    _, b64_part = text.split(";base64,", 1)
    try:
        return base64.b64decode(b64_part, validate=False)
    except binascii.Error as exc:
        raise ValueError("Corrupted base64 image payload") from exc


def resolve_product_image(images_dir: Path | None, barcode: str) -> tuple[Path, str, int] | None:
    if images_dir is None or not images_dir.is_dir():
        return None
    try:
        stem = safe_barcode_stem(barcode)
    except ValueError:
        return None

    for ext in SUPPORTED_EXTS:
        for candidate_name in (f"{stem}{ext}", f"{stem}{ext.upper()}"):
            candidate = images_dir / candidate_name
            if candidate.is_file():
                mime = "image/jpeg" if ext in (".jpg", ".jpeg") else (
                    "image/png" if ext == ".png" else "image/webp"
                )
                st = candidate.stat()
                return candidate, mime, st.st_mtime_ns
    return None


def delete_product_image(images_dir: Path | None, barcode: str) -> bool:
    if images_dir is None or not images_dir.is_dir():
        return False
    stem = safe_barcode_stem(barcode)
    removed = False
    for ext in SUPPORTED_EXTS:
        for candidate_name in (f"{stem}{ext}", f"{stem}{ext.upper()}"):
            candidate = images_dir / candidate_name
            if candidate.is_file():
                candidate.unlink()
                removed = True
    return removed


def save_product_image_bytes(images_dir: Path, barcode: str, raw_bytes: bytes) -> Path:
    ext, _mime = detect_raster_image_type(raw_bytes)
    stem = safe_barcode_stem(barcode)
    images_dir.mkdir(parents=True, exist_ok=True)
    delete_product_image(images_dir, barcode)
    target = images_dir / f"{stem}{ext}"
    tmp_target = images_dir / f".{stem}{ext}.tmp"
    tmp_target.write_bytes(raw_bytes)
    tmp_target.replace(target)
    return target


def save_product_image_data_uri(images_dir: Path, barcode: str, data_uri: str) -> Path:
    raw = decode_data_uri(data_uri)
    return save_product_image_bytes(images_dir, barcode, raw)


def import_images_zip(images_dir: Path, zip_bytes: bytes) -> dict:
    if not zip_bytes:
        raise ValueError("Empty ZIP file")
    images_dir.mkdir(parents=True, exist_ok=True)
    imported_barcodes: list[str] = []
    skipped = 0
    total_uncompressed = 0

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid ZIP archive") from exc

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            if "__MACOSX" in raw_name or ".." in raw_name.split("/"):
                skipped += 1
                continue
            base_name = raw_name.rsplit("/", 1)[-1]
            if base_name.startswith("."):
                skipped += 1
                continue
            dot_idx = base_name.rfind(".")
            if dot_idx <= 0:
                skipped += 1
                continue
            stem_raw = base_name[:dot_idx].strip()
            ext_lower = base_name[dot_idx:].lower()
            if ext_lower not in SUPPORTED_EXTS:
                skipped += 1
                continue
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_ZIP_TOTAL_BYTES or info.file_size > MAX_IMAGE_BYTES:
                raise ValueError("ZIP archive exceeds safe size limit")

            img_bytes = zf.read(info)
            try:
                save_product_image_bytes(images_dir, stem_raw, img_bytes)
                imported_barcodes.append(safe_barcode_stem(stem_raw))
            except ValueError:
                skipped += 1

    return {
        "imported_count": len(imported_barcodes),
        "skipped_count": skipped,
        "barcodes": imported_barcodes,
    }


def build_full_backup_zip(sqlite_bytes: bytes, images_dir: Path | None) -> bytes:
    buf = io.BytesIO()
    photo_count = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pos_store.sqlite3", sqlite_bytes)
        if images_dir is not None and images_dir.is_dir():
            for img_file in sorted(images_dir.iterdir()):
                if img_file.is_file() and img_file.suffix.lower() in SUPPORTED_EXTS and not img_file.name.startswith("."):
                    zf.write(img_file, arcname=f"images/{img_file.name}")
                    photo_count += 1
        manifest = {
            "app": "Thai Retail POS",
            "version": "1.0.0",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sqlite_bytes": len(sqlite_bytes),
            "product_images_count": photo_count,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return buf.getvalue()
