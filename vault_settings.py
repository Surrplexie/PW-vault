"""Persistent UI settings for VaultPass (no secrets — not stored in the vault)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

SETTINGS_FILENAME = "vaultpass.settings.json"
VAULT_FILENAME = "!vault.vpm"
LEGACY_VAULT_FILENAME = "vault.vpm"
_VAULT_MAGIC = b"VAULT1"

CLIP_CLEAR_MIN, CLIP_CLEAR_MAX = 5, 300
HUD_HIDE_MIN, HUD_HIDE_MAX = 5, 120

# 0 = disabled
IDLE_LOCK_CHOICES: tuple[int, ...] = (0, 60, 300, 600, 900, 1800)
IDLE_LOCK_LABELS: dict[int, str] = {
    0: "Off",
    60: "1 minute",
    300: "5 minutes",
    600: "10 minutes",
    900: "15 minutes",
    1800: "30 minutes",
}


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _nearest_idle(val: Any) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return 600
    return min(IDLE_LOCK_CHOICES, key=lambda c: abs(c - n))


@dataclass
class VaultSettings:
    clip_clear_secs: int = 30
    hud_hide_secs: int = 20
    idle_lock_secs: int = 600
    autofill_enabled: bool = True
    blur_secrets: bool = False
    last_vault_path: str = ""
    totp_import_offered: bool = False
    home_notice_seen: bool = False

    def clamp(self) -> "VaultSettings":
        self.clip_clear_secs = _clamp_int(
            self.clip_clear_secs, CLIP_CLEAR_MIN, CLIP_CLEAR_MAX, 30
        )
        self.hud_hide_secs = _clamp_int(
            self.hud_hide_secs, HUD_HIDE_MIN, HUD_HIDE_MAX, 20
        )
        self.idle_lock_secs = _nearest_idle(self.idle_lock_secs)
        self.autofill_enabled = bool(self.autofill_enabled)
        self.blur_secrets = bool(self.blur_secrets)
        self.last_vault_path = str(self.last_vault_path or "")
        self.totp_import_offered = bool(self.totp_import_offered)
        self.home_notice_seen = bool(self.home_notice_seen)
        return self


_CASUAL_PLACES = {
    "downloads": "Downloads",
    "desktop": "Desktop",
    "temp": "Temp",
    "tmp": "Temp",
}


def casual_place(folder: Path) -> str | None:
    """Downloads, Desktop, or Temp when the exe lives in one of those folders."""
    for part in reversed(folder.parts):
        label = _CASUAL_PLACES.get(part.casefold())
        if label:
            return label
    return None


def app_dir() -> Path:
    """Folder that holds the vault file and settings.

    The single-file exe unpacks its runtime into a cache and runs from there.
    The launcher sets ``VAULTPASS_HOME`` to the folder of the exe you opened,
    so the vault stays beside that exe.
    """
    if getattr(sys, "frozen", False):
        home = os.environ.get("VAULTPASS_HOME", "").strip().strip('"')
        if home:
            return Path(home)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def settings_path() -> Path:
    return app_dir() / SETTINGS_FILENAME


def default_vault_path(folder: Path | None = None) -> Path:
    """Vault file that lives beside this exe (or beside the source tree)."""
    base = folder or app_dir()
    old_path = base / LEGACY_VAULT_FILENAME
    new_path = base / VAULT_FILENAME
    # Migrate: keep the old name until the new one exists.
    if old_path.exists() and not new_path.exists():
        return old_path
    return new_path


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _outside_folder(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
    except (OSError, ValueError):
        return True
    return False


def _is_vault_blob(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(len(_VAULT_MAGIC)) == _VAULT_MAGIC
    except OSError:
        return False


def pull_newer_vault(local: Path, source: Path) -> None:
    """Copy ``source`` onto ``local``. The previous local bytes become ``.bak``."""
    data = source.read_bytes()
    if not data.startswith(_VAULT_MAGIC):
        raise ValueError(f"Not a VaultPass file: {source}")
    previous = local.read_bytes() if local.is_file() else b""
    tmp = local.with_name(f"{local.name}.{os.getpid()}.adopt.tmp")
    tmp.write_bytes(data)
    try:
        if previous:
            bak = local.with_name(local.name + ".bak")
            tmp_bak = bak.with_name(f"{bak.name}.{os.getpid()}.tmp")
            tmp_bak.write_bytes(previous)
            tmp_bak.replace(bak)
        os.replace(tmp, local)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def resolve_startup_vault(
    last_vault_path: str = "",
    folder: Path | None = None,
) -> tuple[Path, bool]:
    """Choose the vault to open, and whether settings should store that path.

    The file beside the exe wins when it already exists. A remembered path on
    another drive is not opened instead of it. Settings always live beside the
    exe, and the vault written on close has to as well.

    If that other file is a newer vault blob, it is copied onto the local file
    once (the previous local file is kept as ``.bak``). The returned flag is
    True when ``last_vault_path`` should be rewritten to the local file. A
    failed copy does not retarget, so the next launch tries again.
    """
    local = default_vault_path(folder)
    remembered = Path(last_vault_path) if last_vault_path else None
    if (
        remembered is not None
        and local.is_file()
        and _same_file(remembered, local)
    ):
        return local, False

    if local.is_file():
        if (
            remembered is not None
            and remembered.is_file()
            and not _same_file(remembered, local)
            and _outside_folder(remembered, local.parent)
            and _is_vault_blob(remembered)
            and remembered.stat().st_mtime > local.stat().st_mtime + 1
        ):
            try:
                pull_newer_vault(local, remembered)
            except OSError:
                return local, False
        retarget = str(local) != (last_vault_path or "")
        return local, retarget

    if (
        remembered is not None
        and remembered.is_file()
        and _is_vault_blob(remembered)
    ):
        return remembered, False
    return local, False


def load_settings(path: Path | None = None) -> VaultSettings:
    p = path or settings_path()
    if not p.exists():
        return VaultSettings()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return VaultSettings()
    if not isinstance(raw, dict):
        return VaultSettings()
    known = {f.name for f in fields(VaultSettings)}
    kwargs = {k: raw[k] for k in known if k in raw}
    try:
        return VaultSettings(**kwargs).clamp()
    except (TypeError, ValueError):
        return VaultSettings()


def save_settings(settings: VaultSettings, path: Path | None = None) -> None:
    p = path or settings_path()
    settings.clamp()
    payload = json.dumps(asdict(settings), indent=2) + "\n"
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(p)
