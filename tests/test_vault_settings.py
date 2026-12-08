"""Tests for persistent UI settings."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vault_settings import (
    VaultSettings,
    app_dir,
    casual_place,
    load_settings,
    resolve_startup_vault,
    save_settings,
)
import vault_settings


class VaultSettingsTests(unittest.TestCase):
    def test_defaults(self) -> None:
        s = VaultSettings()
        self.assertEqual(s.clip_clear_secs, 30)
        self.assertEqual(s.hud_hide_secs, 20)
        self.assertEqual(s.idle_lock_secs, 600)
        self.assertTrue(s.autofill_enabled)
        self.assertEqual(s.last_vault_path, "")

    def test_clamp_out_of_range(self) -> None:
        s = VaultSettings(
            clip_clear_secs=9999,
            hud_hide_secs=1,
            idle_lock_secs=123,
        ).clamp()
        self.assertEqual(s.clip_clear_secs, 300)
        self.assertEqual(s.hud_hide_secs, 5)
        self.assertEqual(s.idle_lock_secs, 60)

    def test_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vaultpass.settings.json"
            original = VaultSettings(
                clip_clear_secs=45,
                hud_hide_secs=12,
                idle_lock_secs=900,
                autofill_enabled=False,
                last_vault_path=r"D:\vaults\!vault.vpm",
            )
            save_settings(original, path)
            loaded = load_settings(path)
            self.assertEqual(loaded.clip_clear_secs, 45)
            self.assertEqual(loaded.hud_hide_secs, 12)
            self.assertEqual(loaded.idle_lock_secs, 900)
            self.assertFalse(loaded.autofill_enabled)
            self.assertEqual(loaded.last_vault_path, r"D:\vaults\!vault.vpm")

    def test_missing_file_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            loaded = load_settings(Path(tmp) / "nope.json")
            self.assertEqual(loaded, VaultSettings())

    def test_corrupt_json_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vaultpass.settings.json"
            path.write_text("{not json", encoding="utf-8")
            loaded = load_settings(path)
            self.assertEqual(loaded, VaultSettings())

    def test_casual_place_is_downloads_desktop_or_temp(self) -> None:
        self.assertEqual(casual_place(Path(r"C:\Users\a\Downloads")), "Downloads")
        self.assertEqual(casual_place(Path(r"C:\Users\a\Desktop")), "Desktop")
        self.assertEqual(casual_place(Path(r"C:\Users\a\AppData\Local\Temp")), "Temp")
        self.assertEqual(casual_place(Path("/tmp/vault")), "Temp")
        self.assertIsNone(casual_place(Path(r"C:\Users\a\Documents\GitHub\PW-vault")))

    def test_home_notice_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vaultpass.settings.json"
            save_settings(VaultSettings(home_notice_seen=True), path)
            self.assertTrue(load_settings(path).home_notice_seen)

    def test_unknown_keys_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vaultpass.settings.json"
            path.write_text(
                json.dumps({"clip_clear_secs": 20, "secret": "nope"}),
                encoding="utf-8",
            )
            loaded = load_settings(path)
            self.assertEqual(loaded.clip_clear_secs, 20)
            self.assertFalse(hasattr(loaded, "secret"))

    def test_local_vault_beats_a_remembered_path_on_another_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            other = Path(tmp) / "other"
            home.mkdir()
            other.mkdir()
            local = home / "!vault.vpm"
            external = other / "!vault.vpm"
            local.write_bytes(b"VAULT1-local")
            external.write_bytes(b"VAULT1-newer")
            os.utime(local, (1_000, 1_000))
            os.utime(external, (5_000, 5_000))

            path, retarget = resolve_startup_vault(str(external), home)

            self.assertEqual(path, local)
            self.assertTrue(retarget)
            self.assertEqual(local.read_bytes(), b"VAULT1-newer")
            self.assertEqual((home / "!vault.vpm.bak").read_bytes(), b"VAULT1-local")

    def test_older_external_vault_is_not_copied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            other = Path(tmp) / "other"
            home.mkdir()
            other.mkdir()
            local = home / "!vault.vpm"
            external = other / "!vault.vpm"
            local.write_bytes(b"VAULT1-local")
            external.write_bytes(b"VAULT1-older")
            os.utime(local, (5_000, 5_000))
            os.utime(external, (1_000, 1_000))

            path, retarget = resolve_startup_vault(str(external), home)

            self.assertEqual(path, local)
            self.assertTrue(retarget)
            self.assertEqual(local.read_bytes(), b"VAULT1-local")
            self.assertFalse((home / "!vault.vpm.bak").exists())

    def test_missing_local_vault_uses_remembered_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            other = Path(tmp) / "other"
            home.mkdir()
            other.mkdir()
            external = other / "!vault.vpm"
            external.write_bytes(b"VAULT1-only")

            path, retarget = resolve_startup_vault(str(external), home)

            self.assertEqual(path, external)
            self.assertFalse(retarget)
            self.assertFalse((home / "!vault.vpm").exists())

    def test_same_path_does_not_retarget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            local = home / "!vault.vpm"
            local.write_bytes(b"VAULT1-local")

            path, retarget = resolve_startup_vault(str(local), home)

            self.assertEqual(path, local)
            self.assertFalse(retarget)

    def test_non_vault_external_is_not_copied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            other = Path(tmp) / "other"
            home.mkdir()
            other.mkdir()
            local = home / "!vault.vpm"
            external = other / "!vault.vpm"
            local.write_bytes(b"VAULT1-local")
            external.write_bytes(b"not-a-vault")
            os.utime(local, (1_000, 1_000))
            os.utime(external, (5_000, 5_000))

            path, retarget = resolve_startup_vault(str(external), home)

            self.assertEqual(path, local)
            self.assertTrue(retarget)
            self.assertEqual(local.read_bytes(), b"VAULT1-local")

    def test_legacy_vault_name_when_new_name_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            legacy = home / "vault.vpm"
            legacy.write_bytes(b"VAULT1-legacy")

            path, retarget = resolve_startup_vault("", home)

            self.assertEqual(path, legacy)
            self.assertTrue(retarget)

    def test_app_dir_source_ignores_home_env(self) -> None:
        with patch.dict(os.environ, {"VAULTPASS_HOME": r"D:\elsewhere"}):
            self.assertEqual(app_dir(), Path(vault_settings.__file__).resolve().parent)

    def test_frozen_app_dir_uses_home(self) -> None:
        with patch.object(sys, "frozen", True, create=True), patch.dict(
            os.environ, {"VAULTPASS_HOME": r"D:\apps"}
        ):
            self.assertEqual(app_dir(), Path(r"D:\apps"))

    def test_frozen_app_dir_falls_back_to_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "VaultPass.exe"
            exe.write_bytes(b"")
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", str(exe)
            ), patch.dict(os.environ, {"VAULTPASS_HOME": ""}, clear=False):
                os.environ.pop("VAULTPASS_HOME", None)
                self.assertEqual(app_dir(), Path(tmp))


if __name__ == "__main__":
    unittest.main()