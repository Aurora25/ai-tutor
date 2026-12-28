"""Short-lived HMAC-signed QR pairing bridge, QR SVG renderer, and upload handler."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from src.core.database import Database
from src.core.event_bus import EventBus


ALLOWED_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "image/heif": ".heif",
}

MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12 MB


class QRTokenError(ValueError):
    """Raised when a QR pairing token is malformed, invalid, or expired."""

    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


class UploadValidationError(ValueError):
    """Raised when an uploaded image fails MIME, signature, or size checks."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def detect_lan_ipv4_addresses() -> list[str]:
    """Return likely LAN IPv4 addresses so a phone on the same Wi-Fi can reach this host."""
    found: list[str] = []

    # 1. Preferred route probe (works when default route exists)
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                found.append(ip)
        finally:
            sock.close()
    except OSError:
        pass

    # 2. Fallback to `hostname -I` on Linux
    if shutil.which("hostname"):
        try:
            proc = subprocess.run(
                ["hostname", "-I"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            for token in proc.stdout.strip().split():
                if "." in token and not token.startswith("127.") and token not in found:
                    found.append(token)
        except Exception:
            pass

    if not found:
        found.append("127.0.0.1")
    return found


def render_qr_svg(payload_url: str) -> str:
    """Render a standards-compliant scannable QR code as inline SVG using qrencode."""
    qrencode_bin = shutil.which("qrencode")
    if not qrencode_bin:
        raise RuntimeError(
            "qrencode binary not found on PATH. Install qrencode to generate QR SVGs."
        )
    proc = subprocess.run(
        [qrencode_bin, "-t", "SVG", "-m", "2", "-l", "M", "-o", "-", payload_url],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    return proc.stdout


def detect_image_mime_from_bytes(image_bytes: bytes, declared_mime: str | None = None) -> str:
    """Verify image signature bytes and return canonical MIME type."""
    if not image_bytes:
        raise UploadValidationError("Uploaded image file is empty.")
    if len(image_bytes) > MAX_UPLOAD_BYTES:
        raise UploadValidationError(
            f"Image exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
            status_code=413,
        )

    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(image_bytes) >= 12 and image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    if len(image_bytes) >= 12 and image_bytes[4:8] == b"ftyp":
        brand = image_bytes[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"):
            return "image/heic"

    norm = (declared_mime or "").lower().split(";")[0].strip()
    if norm in ALLOWED_MIME_TO_EXT:
        raise UploadValidationError(
            f"File content does not match a valid {norm} image signature."
        )
    raise UploadValidationError(
        "Unsupported file format. Please capture or upload a JPEG, PNG, WebP, or HEIC photo."
    )


class QRSessionBridge:
    """Issues short-lived HMAC-signed QR pairing tokens and manages mobile uploads."""

    def __init__(
        self,
        *,
        db: Database,
        event_bus: EventBus,
        uploads_dir: Path,
        signing_secret: str | None = None,
        default_ttl_seconds: int = 600,
    ) -> None:
        self.db = db
        self.event_bus = event_bus
        self.uploads_dir = Path(uploads_dir)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self._secret = (signing_secret or secrets.token_hex(32)).encode("utf-8")
        self.default_ttl_seconds = default_ttl_seconds

    def _sign(self, session_id: str, nonce: str) -> str:
        msg = f"{session_id}.{nonce}".encode("utf-8")
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_session(
        self,
        *,
        exercise: dict[str, Any],
        base_url: str,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        ttl = max(30, min(3600, int(ttl_seconds or self.default_ttl_seconds)))
        session_id = f"qr_{uuid.uuid4().hex[:12]}"
        nonce = secrets.token_urlsafe(12)
        sig = self._sign(session_id, nonce)
        token = f"{session_id}.{nonce}.{sig}"
        token_hash = self._hash_token(token)
        expires_at = time.time() + ttl

        grade_level = int(exercise.get("grade_level", 1))
        skill_id = str(exercise.get("skill_id", "custom.handwriting"))
        exercise_id = str(exercise.get("exercise_id", f"custom-{uuid.uuid4().hex[:8]}"))

        session = self.db.create_qr_session(
            session_id=session_id,
            token_hash=token_hash,
            grade_level=grade_level,
            skill_id=skill_id,
            exercise_id=exercise_id,
            exercise_snapshot=exercise,
            expires_at=expires_at,
        )

        clean_base = base_url.rstrip("/")
        capture_url = f"{clean_base}/capture/{token}"
        qr_svg = render_qr_svg(capture_url)

        self.event_bus.publish(
            "QR_SESSION_CREATED",
            {
                "session_id": session_id,
                "exercise_id": exercise_id,
                "expires_at": expires_at,
            },
            session_id=session_id,
        )

        return {
            **session,
            "token": token,
            "capture_url": capture_url,
            "qr_svg": qr_svg,
            "ttl_seconds": ttl,
        }

    def verify_token(self, token: str) -> dict[str, Any]:
        parts = token.split(".")
        if len(parts) != 3:
            raise QRTokenError("Invalid QR pairing link format.", status_code=401)
        session_id, nonce, provided_sig = parts
        expected_sig = self._sign(session_id, nonce)
        if not hmac.compare_digest(provided_sig, expected_sig):
            raise QRTokenError("Invalid or tampered QR pairing token.", status_code=401)

        session = self.db.get_qr_session_by_token_hash(self._hash_token(token))
        if not session or session["session_id"] != session_id:
            raise QRTokenError("QR session not found.", status_code=404)

        if time.time() > float(session["expires_at"]):
            if session["status"] != "expired":
                self.db.update_qr_session_status(session_id, "expired")
            raise QRTokenError(
                "This QR code has expired. Please generate a fresh QR code on the computer.",
                status_code=410,
            )

        return session

    def mark_mobile_connected(self, token: str) -> dict[str, Any]:
        session = self.verify_token(token)
        updated = self.db.update_qr_session_status(
            session["session_id"],
            "mobile_connected" if session["status"] == "waiting" else session["status"],
            mark_mobile_connected=True,
        )
        self.event_bus.publish(
            "SESSION_OPENED_ON_MOBILE",
            {"session_id": session["session_id"]},
            session_id=session["session_id"],
        )
        return updated or session

    def store_uploaded_image(
        self,
        *,
        session: dict[str, Any],
        image_bytes: bytes,
        declared_mime: str | None = None,
    ) -> tuple[str, Path, str]:
        """Validate and persist an uploaded handwriting photo, returning (submission_id, path, mime)."""
        canonical_mime = detect_image_mime_from_bytes(image_bytes, declared_mime)
        ext = ALLOWED_MIME_TO_EXT[canonical_mime]
        submission_id = f"sub_{uuid.uuid4().hex[:12]}"
        filename = f"{session['session_id']}_{submission_id}{ext}"
        dest_path = self.uploads_dir / filename
        dest_path.write_bytes(image_bytes)

        self.db.update_qr_session_status(
            session["session_id"],
            "evaluating",
            mark_mobile_connected=True,
        )
        self.event_bus.publish(
            "PHOTO_UPLOADED",
            {
                "session_id": session["session_id"],
                "submission_id": submission_id,
                "image_url": f"/api/uploads/{filename}",
                "mime_type": canonical_mime,
                "size_bytes": len(image_bytes),
            },
            session_id=session["session_id"],
        )
        return submission_id, dest_path, canonical_mime

    def request_rescan(self, session_id: str, reason: str = "Please retake a clearer photo.") -> dict[str, Any] | None:
        session = self.db.get_qr_session(session_id)
        if not session:
            return None
        updated = self.db.update_qr_session_status(session_id, "rescan_needed")
        self.event_bus.publish(
            "RESCAN_REQUIRED",
            {"session_id": session_id, "reason": reason},
            session_id=session_id,
        )
        return updated

    def resolve_upload_path(self, filename: str) -> Path | None:
        """Safely resolve a stored upload filename without directory traversal."""
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        candidate = (self.uploads_dir / filename).resolve()
        if candidate.parent != self.uploads_dir.resolve() or not candidate.is_file():
            return None
        return candidate
