"""Vault text format, including multiline recovery codes."""

from __future__ import annotations

import unittest

from vault_format import (
    normalize_code_lines,
    parse_vault_text,
    serialize_vault_text,
)


UUIDS = [
    "0dee1181-15d6-4aba-a488-ce543e507710",
    "086625c7-5200-47b1-afa3-bcb82d13cfd5",
    "c5fbc565-5ef0-4c5f-90ae-9ba98719742a",
]


class NormalizeCodeLinesTests(unittest.TestCase):
    def test_keeps_newlines(self) -> None:
        raw = "\n".join(UUIDS) + "\n"
        self.assertEqual(normalize_code_lines(raw), "\n".join(UUIDS))

    def test_splits_concatenated_uuids(self) -> None:
        self.assertEqual(normalize_code_lines("".join(UUIDS)), "\n".join(UUIDS))

    def test_splits_separated_uuids(self) -> None:
        self.assertEqual(
            normalize_code_lines(", ".join(UUIDS)),
            "\n".join(UUIDS),
        )

    def test_leaves_plain_values(self) -> None:
        self.assertEqual(normalize_code_lines("yes"), "yes")
        self.assertEqual(normalize_code_lines("NULL"), "NULL")
        self.assertEqual(
            normalize_code_lines("correct horse battery staple"),
            "correct horse battery staple",
        )

    def test_crlf(self) -> None:
        self.assertEqual(normalize_code_lines("alpha\r\nbeta\r\n"), "alpha\nbeta")


class MultilineRoundTripTests(unittest.TestCase):
    def test_continuation_lines_roundtrip(self) -> None:
        src = (
            "=== Example ===\n"
            "Acc Sec.\n"
            "├─ 2FA (Two-Factor): yes\n"
            "├─ Phrase/Seed: alpha\n"
            "│ beta\n"
            "└─ Extended Recovery: "
            + UUIDS[0]
            + "\n│ "
            + UUIDS[1]
            + "\n│ "
            + UUIDS[2]
            + "\n"
        )
        _pre, entries = parse_vault_text(src)
        fields = dict(entries[0].lines)
        self.assertEqual(fields["Acc Sec. — 2FA (Two-Factor)"], "yes")
        self.assertEqual(fields["Acc Sec. — Phrase/Seed"], "alpha\nbeta")
        self.assertEqual(
            fields["Acc Sec. — Extended Recovery"],
            "\n".join(UUIDS),
        )
        again = parse_vault_text(serialize_vault_text("", entries))[1]
        self.assertEqual(again[0].lines, entries[0].lines)

    def test_single_line_fields_unchanged(self) -> None:
        src = (
            "=== Example ===\n"
            "├─ Website Username: me\n"
            "└─ Website Password: secret\n"
        )
        _pre, entries = parse_vault_text(src)
        out = serialize_vault_text("", entries)
        _pre2, again = parse_vault_text(out)
        self.assertEqual(again[0].lines, entries[0].lines)


if __name__ == "__main__":
    unittest.main()
