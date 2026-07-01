import hashlib
from pathlib import Path

from src.config import settings


def compute_sha256(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def build_storage_path(sha256_hex: str) -> Path:
    return Path(settings.STORAGE_DIR) / sha256_hex[:2] / f"{sha256_hex}.pdf"


def save_pdf(file_bytes: bytes, original_name: str) -> tuple[str, str]:
    """Content-addressed write. Returns (sha256_hex, storage_uri).

    Path layout: {STORAGE_DIR}/{sha[:2]}/{sha}.pdf. If the file already exists
    (same bytes -> same hash), it is not rewritten -- the dedup primitive that
    later short-circuits LLM extraction.
    """
    sha256_hex = compute_sha256(file_bytes)
    path = build_storage_path(sha256_hex)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file_bytes)
    return sha256_hex, str(path)


def read_pdf(storage_uri: str) -> bytes:
    return Path(storage_uri).read_bytes()
