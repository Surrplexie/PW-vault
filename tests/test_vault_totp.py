"""TOTP codes and custom2fa vault import."""

from __future__ import annotations

import json
import os
import unittest

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from vault_totp import (
    TotpAccount,
    current_code,
    decode_secret,
    decrypt_c2fa,
    generate_totp,
    merge_accounts,
    parse_otpauth_uri,
    timestep_at,
)


def _encrypt_c2fa(payload: bytes, passphrase: str) -> bytes:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=210_000,
    ).derive(passphrase.encode("utf-8"))
    ct = AESGCM(key).encrypt(nonce, payload, None)
    return b"C2FA" + bytes([1]) + salt + nonce + ct


class TotpTests(unittest.TestCase):
    def test_rfc6238_sha1_sha256_sha512(self) -> None:
        step = timestep_at(59, 30)
        self.assertEqual(step, 1)
        sha1 = b"12345678901234567890"
        sha256 = b"12345678901234567890123456789012"
        sha512 = b"1234567890123456789012345678901234567890123456789012345678901234"
        self.assertEqual(generate_totp(sha1, step, 8, "SHA1"), 94287082)
        self.assertEqual(generate_totp(sha256, step, 8, "SHA256"), 46119246)
        self.assertEqual(generate_totp(sha512, step, 8, "SHA512"), 90693936)
        # custom2fa hashed the 20-byte seed with every algorithm
        self.assertEqual(generate_totp(sha1, step, 8, "SHA256"), 32247374)
        self.assertEqual(generate_totp(sha1, step, 8, "SHA512"), 69342147)

    def test_decode_secret_ignores_spaces_hyphens_and_padding(self) -> None:
        compact = decode_secret("JBSWY3DPEHPK3PXP")
        self.assertEqual(compact, decode_secret("jbsw y3dp ehpk 3pxp"))
        self.assertEqual(compact, decode_secret("JBSW-Y3DP-EHPK-3PXP"))
        self.assertEqual(compact, decode_secret("JBSWY3DPEHPK3PXP="))

    def test_decode_secret_rejects_blank(self) -> None:
        with self.assertRaises(ValueError):
            decode_secret(" - = \t")

    def test_otpauth_uri(self) -> None:
        uri = (
            "otpauth://totp/Example:alice@example.com"
            "?secret=JBSWY3DPEHPK3PXP&issuer=Example&algorithm=SHA256&period=60&digits=8"
        )
        account = parse_otpauth_uri(uri)
        self.assertEqual(account.issuer, "Example")
        self.assertEqual(account.label, "alice@example.com")
        self.assertEqual(account.algorithm, "SHA256")
        self.assertEqual(account.period_seconds, 60)
        self.assertEqual(account.digits, 8)
        self.assertEqual(len(current_code(account, now=59)), 8)

    def test_rejects_non_otpauth(self) -> None:
        with self.assertRaises(ValueError):
            parse_otpauth_uri("https://example.com/not-otp")

    def test_c2fa_roundtrip_and_merge(self) -> None:
        secret = list(decode_secret("JBSWY3DPEHPK3PXP"))
        payload = json.dumps([{
            "issuer": "GitHub",
            "label": "me",
            "secret": secret,
            "algorithm": "SHA1",
            "period_seconds": 30,
            "digits": 6,
            "category": "Work",
        }]).encode("utf-8")
        blob = _encrypt_c2fa(payload, "correct horse")
        loaded = decrypt_c2fa(blob, "correct horse")
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].issuer, "GitHub")
        self.assertEqual(loaded[0].category, "Work")
        self.assertEqual(loaded[0].secret, bytes(secret))
        with self.assertRaises(ValueError):
            decrypt_c2fa(blob, "nope")
        existing = [TotpAccount(issuer="GitHub", label="me", secret=bytes(secret))]
        self.assertEqual(merge_accounts(existing, loaded), 0)
        other = TotpAccount(issuer="Mail", label="me", secret=b"\x01\x02")
        self.assertEqual(merge_accounts(existing, [other]), 1)
        self.assertEqual(len(existing), 2)


if __name__ == "__main__":
    unittest.main()
