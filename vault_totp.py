"""TOTP accounts stored inside the VaultPass vault.

Code generation follows RFC 6238. An existing custom2fa file (magic ``C2FA``)
can be decrypted once and folded into the vault under the same master password.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ALGORITHMS = ("SHA1", "SHA256", "SHA512")
_DIGESTS = {
    "SHA1": hashlib.sha1,
    "SHA256": hashlib.sha256,
    "SHA512": hashlib.sha512,
}
_C2FA_MAGIC = b"C2FA"
_C2FA_ITERATIONS = 210_000


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class TotpAccount:
    issuer: str
    label: str
    secret: bytes
    algorithm: str = "SHA1"
    period_seconds: int = 30
    digits: int = 6
    category: str = ""
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = new_id()
        self.algorithm = (self.algorithm or "SHA1").upper()
        self.issuer = self.issuer or ""
        self.label = self.label or ""
        self.category = self.category or ""

    def display_name(self) -> str:
        issuer = self.issuer.strip()
        label = self.label.strip()
        if issuer and label and issuer.lower() == label.lower():
            return issuer
        if issuer and label:
            return f"{issuer} — {label}"
        return issuer or label or "Account"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "issuer": self.issuer,
            "label": self.label,
            "secret_b64": base64.b64encode(self.secret).decode("ascii"),
            "algorithm": self.algorithm,
            "period_seconds": self.period_seconds,
            "digits": self.digits,
            "category": self.category,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TotpAccount":
        raw = d.get("secret_b64") or d.get("secret") or ""
        if isinstance(raw, str):
            secret = base64.b64decode(raw) if raw else b""
        elif isinstance(raw, list):
            secret = bytes(int(n) & 0xFF for n in raw)
        else:
            secret = b""
        return cls(
            id=str(d.get("id") or ""),
            issuer=str(d.get("issuer") or ""),
            label=str(d.get("label") or ""),
            secret=secret,
            algorithm=str(d.get("algorithm") or "SHA1"),
            period_seconds=int(d.get("period_seconds") or 30),
            digits=int(d.get("digits") or 6),
            category=str(d.get("category") or ""),
        )


def normalize_secret_str(raw: str) -> str:
    return "".join(
        c for c in raw if not c.isspace() and c not in "-="
    ).upper()


def decode_secret(raw: str) -> bytes:
    normalized = normalize_secret_str(raw)
    if not normalized:
        raise ValueError("Invalid secret")
    pad = (-len(normalized)) % 8
    try:
        return base64.b32decode(normalized + ("=" * pad), casefold=True)
    except Exception as exc:
        raise ValueError("Invalid secret") from exc


def encode_secret(secret: bytes) -> str:
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def validate_params(period_seconds: int, digits: int, algorithm: str) -> None:
    if algorithm not in _DIGESTS:
        raise ValueError("Invalid TOTP parameters")
    if not 1 <= int(period_seconds) <= 86400:
        raise ValueError("Invalid TOTP parameters")
    if not 4 <= int(digits) <= 10:
        raise ValueError("Invalid TOTP parameters")


def timestep_at(unix_seconds: int, period_seconds: int) -> int:
    validate_params(period_seconds, 6, "SHA1")
    period = int(period_seconds)
    if unix_seconds < 0:
        return -((-unix_seconds) // period)  # floor div toward -inf, unused in practice
    return unix_seconds // period


def generate_totp(secret: bytes, timestep: int, digits: int, algorithm: str) -> int:
    validate_params(30, digits, algorithm)
    if not secret:
        raise ValueError("Invalid secret")
    digest = _DIGESTS[algorithm]
    mac = hmac.new(secret, struct.pack(">Q", int(timestep)), digest).digest()
    offset = mac[-1] & 0x0F
    binary = (
        ((mac[offset] & 0x7F) << 24)
        | (mac[offset + 1] << 16)
        | (mac[offset + 2] << 8)
        | mac[offset + 3]
    )
    return binary % (10 ** int(digits))


def format_totp_code(code: int, digits: int) -> str:
    return f"{int(code):0{int(digits)}d}"


def current_code(account: TotpAccount, now: float | None = None) -> str:
    validate_params(account.period_seconds, account.digits, account.algorithm)
    moment = time.time() if now is None else now
    step = timestep_at(int(moment), account.period_seconds)
    code = generate_totp(account.secret, step, account.digits, account.algorithm)
    return format_totp_code(code, account.digits)


def seconds_remaining(period_seconds: int, now: float | None = None) -> int:
    moment = time.time() if now is None else now
    period = int(period_seconds)
    left = period - (int(moment) % period)
    return period if left == 0 else left


def parse_otpauth_uri(uri: str) -> TotpAccount:
    parsed = urlparse((uri or "").strip())
    if parsed.scheme.lower() != "otpauth" or (parsed.hostname or "").lower() != "totp":
        raise ValueError("Invalid OTP URI")
    path = unquote(parsed.path or "").lstrip("/")
    if not path:
        raise ValueError("Invalid OTP URI")
    issuer_from_label = ""
    label = path
    if ":" in path:
        issuer_from_label, label = path.split(":", 1)
    query = parse_qs(parsed.query, keep_blank_values=True)

    def one(key: str) -> str:
        vals = query.get(key) or []
        return vals[0] if vals else ""

    secret = decode_secret(one("secret"))
    algorithm = (one("algorithm") or "SHA1").upper()
    try:
        period = int(one("period") or "30")
        digits = int(one("digits") or "6")
    except ValueError as exc:
        raise ValueError("Invalid OTP URI") from exc
    validate_params(period, digits, algorithm)
    return TotpAccount(
        issuer=one("issuer") or issuer_from_label,
        label=label,
        secret=secret,
        algorithm=algorithm,
        period_seconds=period,
        digits=digits,
    )


def _secret_from_c2fa(value: object) -> bytes:
    if isinstance(value, str):
        try:
            return base64.b64decode(value)
        except Exception:
            return decode_secret(value)
    if isinstance(value, list):
        return bytes(int(n) & 0xFF for n in value)
    raise ValueError("Invalid secret")


def decrypt_c2fa(blob: bytes, passphrase: str) -> list[TotpAccount]:
    """Read a custom2fa ``accounts.c2fa`` / ``!2fa`` blob."""
    if not passphrase:
        raise ValueError("Invalid passphrase")
    if len(blob) < 4 + 1 + 16 + 12 or blob[:4] != _C2FA_MAGIC:
        raise ValueError("Not a custom2fa file")
    if blob[4] != 1:
        raise ValueError("Unsupported custom2fa version")
    salt = blob[5:21]
    nonce = blob[21:33]
    ciphertext = blob[33:]
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_C2FA_ITERATIONS,
    )
    key = kdf.derive(passphrase.encode("utf-8"))
    try:
        plain = AESGCM(key).decrypt(nonce, ciphertext, None)
    except Exception as exc:
        raise ValueError("Wrong password or damaged 2FA file") from exc
    try:
        raw = json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Damaged 2FA file") from exc
    if not isinstance(raw, list):
        raise ValueError("Damaged 2FA file")
    accounts: list[TotpAccount] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        secret = _secret_from_c2fa(item.get("secret"))
        algorithm = str(item.get("algorithm") or "SHA1").upper()
        period = int(item.get("period_seconds") or 30)
        digits = int(item.get("digits") or 6)
        validate_params(period, digits, algorithm)
        accounts.append(TotpAccount(
            issuer=str(item.get("issuer") or ""),
            label=str(item.get("label") or ""),
            secret=secret,
            algorithm=algorithm,
            period_seconds=period,
            digits=digits,
            category=str(item.get("category") or ""),
        ))
    return accounts


def merge_accounts(existing: list[TotpAccount], incoming: list[TotpAccount]) -> int:
    """Append accounts whose secret is not already stored. Returns how many were added."""
    seen = {a.secret for a in existing}
    added = 0
    for account in incoming:
        if not account.secret or account.secret in seen:
            continue
        existing.append(account)
        seen.add(account.secret)
        added += 1
    return added


def c2fa_candidates() -> list[Path]:
    """Places the old authenticator may have left a vault."""
    names = ("accounts.c2fa", "!2fa")
    found: list[Path] = []

    def add(path: Path) -> None:
        try:
            resolved = path.expanduser()
        except OSError:
            return
        if resolved not in found:
            found.append(resolved)

    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    if appdata:
        cfg = Path(appdata) / "custom2fa" / "config.json"
        if cfg.is_file():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                data = {}
            db = str(data.get("db_path") or "").strip()
            if db:
                add(Path(db))
    if local:
        for name in names:
            add(Path(local) / "custom2fa" / name)
    here = Path(__file__).resolve().parent
    for name in names:
        add(here / name)
    add(Path(r"E:\!apps\!2fa"))
    return [p for p in found if p.is_file()]
