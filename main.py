"""VaultPass — offline vault  (passwords · cards · addresses · login groups · images)."""

from __future__ import annotations

import base64
import io
import os
import subprocess
import tkinter as tk
from dataclasses import replace as dc_replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

# Pillow, cryptography, and the autofill modules load after the unlock
# window is on screen. See _load_runtime().
PIL_OK = False
Image = None
ImageTk = None
decrypt_vault = None
encrypt_vault = None
restore_vault_from_backup = None
save_vault_blob = None
vault_backup_path = None
BrowserWatcher = None
AutofillHUD = None
hud_find_matches = None

from vault_format import (
    SiteEntry, normalize_code_lines, parse_vault_text, serialize_vault_text,
)
from vault_items import (
    AddressEntry, CardEntry, ImageEntry, LoginGroup, parse_preamble,
)
from vault_search import build_matcher, describe_query, score_entry
from vault_settings import (
    IDLE_LOCK_CHOICES, IDLE_LOCK_LABELS, VaultSettings,
    app_dir, casual_place, load_settings, resolve_startup_vault, save_settings,
)
from vault_totp import (
    TotpAccount,
    c2fa_candidates,
    current_code,
    decode_secret,
    decrypt_c2fa,
    encode_secret,
    merge_accounts,
    parse_otpauth_uri,
    seconds_remaining,
)

# ── palette ───────────────────────────────────────────────────────────────────
BG      = "#16161e"
SIDE    = "#1c1c28"
HEADER  = "#22222f"
PANEL   = "#2c2d3f"
INPUT   = "#383a50"
ACCENT  = "#7965c8"
ACTH    = "#6856b8"
FG      = "#cdd6f4"
MUTED   = "#7f849c"
BORDER  = "#4c4f68"
DANGER  = "#e06c75"
DANGERH = "#c0545e"
GREEN   = "#a6e3a1"
YELLOW  = "#f9e2af"

APP_NAME        = "VaultPass"
CLIP_CLEAR_SECS = 30

TABS = [
    ("passwords", "🔑", "Passwords"),
    ("totp",      "⏱", "2FA"),
    ("cards",     "💳", "Cards"),
    ("addresses", "🏠", "Addresses"),
    ("logins",    "🔗", "Login Via"),
    ("images",    "🖼", "Images"),
]

# Shown in the detail pane when a tab has nothing in it yet.
_TAB_EMPTY: dict[str, tuple[str, str]] = {
    "passwords": ("Passwords", "Usernames and passwords for the sites you use."),
    "totp":      ("2FA", "Codes that refresh on a timer. Add one here, or import an old 2FA vault from the File menu."),
    "cards":     ("Cards", "A card number, expiry, and the bank it came from."),
    "addresses": ("Addresses", "Home, work, or shipping. The full address copies in one click."),
    "logins":    ("Login via", "One Apple, Google, or email login, and every site that uses it."),
    "images":    ("Images", "A photo of an ID, card, or document. It stays inside this vault."),
}

# Template fields for password entries
TEMPLATE_FIELDS: list[tuple[str, bool]] = [
    ("Website Login Using",           False),
    ("Account Type",                  False),
    ("Website Username",              False),
    ("Website Password",              True),
    ("Website Email",                 False),
    ("Website Phone Number",          False),
    ("Acc Sec. — 2FA (Two-Factor)",   False),
    ("Acc Sec. — Phrase/Seed",        True),
    ("Acc Sec. — Linked Accounts",    False),
    ("Acc Sec. — Extended Recovery",  True),
    ("Add. Data. — Slot A",           False),
    ("Add. Data. — Slot B",           False),
    ("Add. Data. — Slot C",           False),
]
# "number" is intentionally absent: it also matches phone numbers.
_SENSITIVE = ("password", "phrase", "seed", "recovery", "secret", "token", "key",
              "cvv", "pin")
_NULL_VALS = frozenset({"NULL", "NULLAAA", "NULLBBB", "NULLCCC", "NULLDDD", ""})
# Shown first on a password form. Everything else sits behind More fields.
_PRIMARY_FIELDS = frozenset({
    "Website Username",
    "Website Password",
    "Website Email",
})
# Fields that hold pasted codes, seeds, or notes. A single-line entry
# strips newlines, so these use a text box that keeps one item per line.
_MULTILINE_FIELDS = frozenset({
    "Acc Sec. — 2FA (Two-Factor)",
    "Acc Sec. — Phrase/Seed",
    "Acc Sec. — Extended Recovery",
    "Add. Data. — Slot A",
    "Add. Data. — Slot B",
    "Add. Data. — Slot C",
})

MAX_IMAGE_KB = 1024   # warn above this


def _blank_if_null(value: str) -> str:
    """Show a blank box for an empty vault field. The file still stores NULL."""
    text = value or ""
    return "" if text.strip() in _NULL_VALS else text


def _stored_field(raw: str) -> str:
    """Blank form fields stay compatible with entries that already say NULL."""
    return (raw or "").strip() or "NULL"


def _wheel_steps(delta: int) -> int:
    """One notch, including a trackpad tick smaller than the usual 120."""
    if not delta:
        return 0
    if abs(delta) < 120:
        return -1 if delta > 0 else 1
    steps = int(-delta / 120)
    return steps or (-1 if delta > 0 else 1)


def _scroll_target(widget: tk.Misc | None) -> tk.Misc | None:
    """Nearest list, overflowing text box, or canvas under the pointer."""
    while widget is not None:
        kind = widget.winfo_class()
        if kind == "Listbox":
            return widget
        if kind in ("Text", "Canvas"):
            try:
                first, last = widget.yview()
            except tk.TclError:
                first, last = 0.0, 1.0
            if first > 0.001 or last < 0.999:
                return widget
        widget = getattr(widget, "master", None)
    return None


def _is_sensitive(key: str) -> bool:
    k = key.lower()
    return any(s in k for s in _SENSITIVE)


def _is_multiline(key: str) -> bool:
    if key in _MULTILINE_FIELDS:
        return True
    return key not in {k for k, _ in TEMPLATE_FIELDS}


def _safe_attr(key: str) -> str:
    return re.sub(r"\W+", "_", key)


import re as _re_module
re = _re_module   # keep short alias


def _field_says_yes(val: str) -> bool:
    """The 2FA note is exactly yes, so the row can copy a matching code."""
    return (val or "").strip().lower() == "yes"


def _norm_name(value: str) -> str:
    text = (value or "").strip().lower()
    text = re.sub(r"^https?://", "", text)
    text = text.split("/")[0].split("?")[0]
    if text.startswith("www."):
        text = text[4:]
    return text.rstrip(".")


def matching_totp(entry_name: str, accounts: list[TotpAccount]) -> TotpAccount | None:
    """2FA account whose name is the open password entry.

    An exact issuer, label, or display name wins. A site host such as
    cloudflare.com also matches an account named cloudflare.
    """
    entry = _norm_name(entry_name)
    if not entry:
        return None
    stem = entry.split(".")[0]
    exact: list[TotpAccount] = []
    loose: list[TotpAccount] = []
    for account in accounts:
        names = [
            name for name in (
                _norm_name(account.issuer),
                _norm_name(account.label),
                _norm_name(account.display_name()),
            ) if name
        ]
        if entry in names:
            exact.append(account)
            continue
        if len(stem) < 3:
            continue
        if stem in names or any(name.split(".")[0] == stem for name in names):
            loose.append(account)
    if exact:
        return exact[0]
    return loose[0] if loose else None


def random_password(length: int = 25) -> str:
    """25-character password using the generator's four character pools."""
    import secrets
    import string

    if length < 4:
        raise ValueError("Password length must be at least 4")
    pools = (
        string.ascii_uppercase,
        string.ascii_lowercase,
        string.digits,
        string.punctuation,
    )
    chars = [secrets.choice(pool) for pool in pools]
    alphabet = "".join(pools)
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(pools)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def replace_site_password(ent: SiteEntry, password: str) -> SiteEntry:
    """Put password on the Website Password line, adding that line if needed."""
    lines: list[tuple[str, str]] = []
    found = False
    for key, val in ent.lines:
        if key == "Website Password" and not found:
            lines.append((key, password))
            found = True
        else:
            lines.append((key, val))
    if found:
        return SiteEntry(domain=ent.domain, lines=lines)
    with_pw: list[tuple[str, str]] = []
    inserted = False
    for key, val in lines:
        with_pw.append((key, val))
        if key == "Website Username" and not inserted:
            with_pw.append(("Website Password", password))
            inserted = True
    if not inserted:
        with_pw.append(("Website Password", password))
    return SiteEntry(domain=ent.domain, lines=with_pw)


# ── theme ─────────────────────────────────────────────────────────────────────

def apply_theme(root: tk.Tk) -> None:
    root.configure(bg=BG)
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=FG,
                troughcolor=PANEL, focuscolor=ACCENT,
                bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                relief="flat")
    s.configure("TFrame",         background=BG)
    s.configure("Panel.TFrame",   background=PANEL)
    s.configure("TLabel",         background=BG, foreground=FG, font=("Segoe UI", 10))
    s.configure("Title.TLabel",   background=BG, foreground=FG, font=("Segoe UI", 18, "bold"))
    s.configure("Sub.TLabel",     background=BG, foreground=MUTED, font=("Segoe UI", 9))
    s.configure("TEntry",
        fieldbackground=INPUT, foreground=FG, insertcolor=FG,
        bordercolor=BORDER, padding=(6, 4), font=("Segoe UI", 10))
    s.map("TEntry",
          bordercolor=[("focus", ACCENT)],
          fieldbackground=[("readonly", INPUT), ("disabled", INPUT)],
          foreground=[("readonly", FG), ("disabled", MUTED)])
    # Readonly comboboxes paint the whole value as a selection. If that
    # selection uses the light system colors, the text vanishes on the dark UI.
    s.configure("TCombobox",
        fieldbackground=INPUT, background=INPUT, foreground=FG,
        arrowcolor=FG, bordercolor=BORDER, insertcolor=FG,
        selectbackground=INPUT, selectforeground=FG,
        padding=(6, 4), font=("Segoe UI", 10))
    s.map("TCombobox",
          fieldbackground=[
              ("readonly", INPUT), ("disabled", INPUT), ("focus", INPUT),
          ],
          foreground=[
              ("readonly", FG), ("disabled", FG), ("focus", FG),
          ],
          selectbackground=[
              ("readonly", INPUT), ("focus", INPUT), ("!focus", INPUT),
          ],
          selectforeground=[
              ("readonly", FG), ("focus", FG), ("!focus", FG),
          ],
          background=[("readonly", INPUT), ("active", BORDER), ("pressed", ACCENT)],
          arrowcolor=[("readonly", FG), ("disabled", MUTED), ("active", FG)],
          bordercolor=[("focus", ACCENT), ("readonly", BORDER)])
    s.configure("TSpinbox",
        fieldbackground=INPUT, foreground=FG, arrowcolor=FG,
        bordercolor=BORDER, insertcolor=FG,
        selectbackground=ACCENT, selectforeground="white",
        padding=(6, 4), font=("Segoe UI", 10))
    s.map("TSpinbox",
          fieldbackground=[("readonly", INPUT), ("disabled", INPUT)],
          foreground=[("readonly", FG), ("disabled", MUTED)],
          arrowcolor=[("disabled", MUTED), ("readonly", FG)])
    root.option_add("*TCombobox*Listbox.background", INPUT)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "white")
    root.option_add("*TCombobox*Listbox.font", "{Segoe UI} 10")
    s.configure("TButton",
        background=PANEL, foreground=FG, bordercolor=BORDER,
        padding=(10, 5), font=("Segoe UI", 10))
    s.map("TButton", background=[("active", BORDER)])
    s.configure("Accent.TButton",
        background=ACCENT, foreground="white", bordercolor=ACCENT, padding=(10, 5))
    s.map("Accent.TButton", background=[("active", ACTH)])
    s.configure("Danger.TButton",
        background=DANGER, foreground="white", bordercolor=DANGER, padding=(10, 5))
    s.map("Danger.TButton", background=[("active", DANGERH)])
    s.configure("Small.TButton",
        background=PANEL, foreground=FG, bordercolor=BORDER,
        padding=(5, 2), font=("Segoe UI", 8))
    s.map("Small.TButton", background=[("active", ACCENT)])
    s.configure("Treeview",
        background=PANEL, foreground=FG, fieldbackground=PANEL,
        bordercolor=BORDER, rowheight=28, font=("Segoe UI", 10))
    s.configure("Treeview.Heading",
        background=BG, foreground=MUTED, font=("Segoe UI", 9))
    s.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "white")])
    s.configure("TScrollbar",
        background=PANEL, troughcolor=BG, bordercolor=BG,
        arrowcolor=MUTED, gripcount=0, width=8)
    s.configure("TLabelframe",       background=PANEL, bordercolor=BORDER)
    s.configure("TLabelframe.Label", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))


# ── shared detail helpers ─────────────────────────────────────────────────────

def _detail_btn(parent: tk.Widget, text: str, cmd, bg: str = ACCENT) -> tk.Button:
    fg = DANGER if bg == DANGER else ACCENT
    return tk.Button(parent, text=text, bg=PANEL, fg=fg,
                     relief="flat", font=("Segoe UI", 9),
                     activebackground=PANEL, activeforeground=FG,
                     cursor="hand2", bd=0, padx=8, pady=2, command=cmd)


def _copy_btn(parent: tk.Widget, val: str, copy_fn) -> tk.Button:
    return tk.Button(parent, text="Copy", bg=INPUT, fg=FG,
                     relief="flat", font=("Segoe UI", 8),
                     activebackground=ACCENT, activeforeground="white",
                     cursor="hand2", bd=0, padx=8, pady=2,
                     command=lambda: copy_fn(val))


def _field_row(parent: tk.Widget, key: str, val: str, copy_fn,
               secret: bool = False,
               shows_dict: dict | None = None,
               start_hidden: bool = False,
               on_click=None) -> None:
    """Render one key/value row in the detail panel.

    Clicking hidden dots shows the secret. Clicking a value that is already
    on screen copies it, or runs on_click when that row has its own action.
    """
    row = tk.Frame(parent, bg=PANEL)
    row.pack(fill="x", pady=2)
    tk.Label(row, text=key, bg=PANEL, fg=MUTED,
             font=("Segoe UI", 9), anchor="w").pack(side="left", padx=(0, 10))
    nlines = val.count("\n") + 1 if val else 1
    if secret and shows_dict is not None and key not in shows_dict:
        shows_dict[key] = not start_hidden
    revealed = (not secret) or (shows_dict or {}).get(key, not start_hidden)
    if secret and not revealed:
        disp = "\n".join("••••••••" for _ in range(nlines)) if nlines > 1 else "••••••••"
    else:
        disp = val
    lbl = tk.Label(row, text=disp, bg=PANEL, fg=FG,
                   font=("Consolas" if secret or "\n" in val else "Segoe UI", 10),
                   anchor="nw", justify="left", wraplength=380)
    lbl.pack(side="left", fill="x", expand=True, anchor="n")
    copyable = val not in _NULL_VALS

    def _revealed() -> bool:
        return (not secret) or (shows_dict or {}).get(key, not start_hidden)

    def _hidden_text() -> str:
        return "\n".join("••••••••" for _ in range(nlines)) if nlines > 1 else "••••••••"

    def _interactive() -> bool:
        if secret and shows_dict is not None:
            return True
        if on_click is not None and _revealed():
            return True
        return copyable and _revealed()

    def _arm_cursor() -> None:
        lbl.configure(cursor="hand2" if _interactive() else "")

    def _paint(shown: bool) -> None:
        if shows_dict is not None:
            shows_dict[key] = shown
        lbl.config(text=val if shown else _hidden_text(), justify="left")
        _arm_cursor()

    def _click(_e: tk.Event | None = None) -> None:
        if secret and shows_dict is not None and not _revealed():
            _paint(True)
            return
        if not _revealed():
            return
        if on_click is not None:
            on_click()
            return
        if copyable:
            copy_fn(val)

    def _hover_on(_e: tk.Event) -> None:
        if _interactive():
            lbl.configure(fg=ACCENT)

    def _hover_off(_e: tk.Event) -> None:
        lbl.configure(fg=FG)

    if secret or copyable or on_click is not None:
        lbl.bind("<Button-1>", _click)
        lbl.bind("<Enter>", _hover_on)
        lbl.bind("<Leave>", _hover_off)
    _arm_cursor()
    if secret and shows_dict is not None:
        def _toggle() -> None:
            _paint(not _revealed())

        tk.Button(row, text="👁", bg=PANEL, fg=MUTED,
                  relief="flat", font=("Segoe UI", 9),
                  activebackground=BORDER, activeforeground=FG,
                  cursor="hand2", bd=0, padx=4,
                  command=_toggle).pack(side="right", padx=(0, 2), anchor="n")


# ── dialogs ───────────────────────────────────────────────────────────────────

class _ScrollDialog(tk.Toplevel):
    """Base dialog with a scrollable inner frame."""
    def __init__(self, parent: tk.Tk, title: str, w: int = 500, h: int = 560) -> None:
        super().__init__(parent)
        self.configure(bg=BG)
        self.title(title)
        self.geometry(f"{w}x{h}")
        self.minsize(360, 240)
        self.grab_set()
        self.result: Any = None
        # scrollable body
        container = ttk.Frame(self, style="Panel.TFrame", padding=(12, 8))
        container.pack(fill="both", expand=True)
        canvas = tk.Canvas(container, bg=PANEL, highlightthickness=0)
        sb = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=PANEL)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", self._sync_scroll)
        canvas.bind("<Configure>", lambda e: (
            canvas.itemconfig(win, width=e.width), self._sync_scroll()))
        canvas.bind("<MouseWheel>", self._on_wheel)
        self._canvas = canvas
        self._sb = sb
        self.inner = inner
        # button bar
        self._bar = ttk.Frame(self, padding=(12, 6))
        self._bar.pack(fill="x")

    def _schedule_sync(self) -> None:
        """Sync after layout, without a callback that dies with this dialog."""
        host = self.master

        def _run() -> None:
            try:
                if self.winfo_exists():
                    self._sync_scroll()
            except tk.TclError:
                pass

        try:
            host.after_idle(_run)
        except tk.TclError:
            pass

    def _sync_scroll(self, _e: tk.Event | None = None) -> None:
        try:
            if not self.winfo_exists():
                return
            canvas = self._canvas
        except tk.TclError:
            return
        bbox = canvas.bbox("all")
        canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
        if not bbox:
            if self._sb.winfo_ismapped():
                self._sb.pack_forget()
            return
        content_h = bbox[3] - bbox[1]
        if content_h <= canvas.winfo_height() + 2:
            if self._sb.winfo_ismapped():
                self._sb.pack_forget()
            canvas.yview_moveto(0)
        elif not self._sb.winfo_ismapped():
            self._sb.pack(side="right", fill="y")

    def _on_wheel(self, event: tk.Event) -> str:
        steps = _wheel_steps(int(getattr(event, "delta", 0) or 0))
        if steps:
            self._canvas.yview_scroll(steps, "units")
        return "break"

    def _more_body(self, filled: bool) -> tk.Frame:
        """Extra fields. Opens on its own when an existing entry already uses them."""
        toggle = tk.Label(self.inner, text="", bg=PANEL, fg=ACCENT,
                          font=("Segoe UI", 9), cursor="hand2")
        toggle.pack(anchor="w", pady=(12, 2))
        body = tk.Frame(self.inner, bg=PANEL)
        state = {"on": filled}

        def _paint() -> None:
            if state["on"]:
                body.pack(fill="x")
                toggle.config(text="Fewer fields")
            else:
                body.pack_forget()
                toggle.config(text="More fields")
            self._schedule_sync()

        def _flip(_e: tk.Event | None = None) -> None:
            state["on"] = not state["on"]
            _paint()

        toggle.bind("<Button-1>", _flip)
        _paint()
        return body

    def _add_save_cancel(self, save_cmd) -> None:
        ttk.Separator(self, orient="horizontal").pack(fill="x")
        ttk.Button(self._bar, text="Cancel", command=self.destroy).pack(
            side="right", padx=(6, 0))
        ttk.Button(self._bar, text="Save", style="Accent.TButton",
                   command=save_cmd).pack(side="right")
        self._schedule_sync()

    def _row(self, label: str, var: tk.StringVar,
             show: str = "", width: int = 38, parent=None) -> ttk.Entry:
        p = parent or self.inner
        tk.Label(p, text=label, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 1))
        e = ttk.Entry(p, textvariable=var, show=show, width=width)
        e.pack(fill="x", padx=2)
        return e

    def _dropdown(self, label: str, var: tk.StringVar, choices: list[str],
                  parent=None) -> None:
        p = parent or self.inner
        tk.Label(p, text=label, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 1))
        cb = ttk.Combobox(p, textvariable=var,
                          values=choices, state="readonly")
        cb.pack(fill="x", padx=2)


class EntryDialog(_ScrollDialog):
    """Add / edit a password SiteEntry."""

    def __init__(self, parent: tk.Tk, existing: SiteEntry | None = None) -> None:
        super().__init__(parent, "Edit entry" if existing else "New entry", 520, 460)
        self._shows: dict[str, bool] = {}
        self._sec_entries: dict[str, ttk.Entry] = {}
        self._line_widgets: dict[str, tk.Text] = {}
        self._line_values: dict[str, str] = {}
        self._line_secret: dict[str, bool] = {}
        self._readers: list[tuple[str, Any]] = []
        self._build(existing)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _build(self, existing: SiteEntry | None) -> None:
        tk.Label(self.inner, text="Domain / Site name",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 1))
        self.domain_var = tk.StringVar(value=existing.domain if existing else "")
        de = ttk.Entry(self.inner, textvariable=self.domain_var)
        de.pack(fill="x", padx=2, pady=(0, 6)); de.focus()

        existing_dict = dict(existing.lines) if existing else {}
        for key, is_secret in TEMPLATE_FIELDS:
            if key not in _PRIMARY_FIELDS:
                continue
            self._add_field(key, key, _blank_if_null(existing_dict.get(key, "")),
                            is_secret)

        template_keys = {k for k, _ in TEMPLATE_FIELDS}
        custom = [(k, v) for k, v in (existing.lines if existing else [])
                  if k not in template_keys]
        extra = [k for k, _ in TEMPLATE_FIELDS if k not in _PRIMARY_FIELDS]
        filled = any(
            _blank_if_null(existing_dict.get(k, "")) for k in extra
        ) or any(_blank_if_null(v) for _k, v in custom)
        more = self._more_body(filled)
        last_section: str | None = None
        for key, is_secret in TEMPLATE_FIELDS:
            if key in _PRIMARY_FIELDS:
                continue
            section = key.split(" — ")[0] if " — " in key else None
            display = key.split(" — ")[1] if " — " in key else key
            if section and section != last_section:
                sf = tk.Frame(more, bg=PANEL)
                sf.pack(fill="x", pady=(10, 2))
                tk.Frame(sf, bg=ACCENT, height=1).pack(fill="x")
                tk.Label(sf, text=section, bg=PANEL, fg=MUTED,
                         font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(3, 0))
                last_section = section
            self._add_field(key, display, _blank_if_null(existing_dict.get(key, "")),
                            is_secret, parent=more)
        for key, val in custom:
            self._add_field(key, f"[custom] {key}", _blank_if_null(val),
                            _is_sensitive(key), parent=more)

        self._add_save_cancel(self._save)

    def _add_field(self, key: str, display: str, value: str, is_secret: bool,
                   parent=None) -> None:
        p = parent or self.inner
        tk.Label(p, text=display, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(5, 1))
        er = tk.Frame(p, bg=PANEL)
        er.pack(fill="x")
        if _is_multiline(key):
            self._add_linebox(er, key, value, is_secret)
            return
        var = tk.StringVar(value=value)
        if is_secret:
            self._shows[key] = not bool(value.strip())
        ent = ttk.Entry(
            er, textvariable=var,
            show="" if (not is_secret or self._shows.get(key)) else "•",
        )
        ent.pack(side="left", fill="x", expand=True, padx=2)
        if is_secret:
            self._sec_entries[key] = ent
            ttk.Button(er, text="👁", style="Small.TButton", width=3,
                       command=lambda k=key: self._toggle(k)).pack(
                side="left", padx=(4, 0))
            ttk.Button(er, text="🎲", style="Small.TButton", width=3,
                       command=lambda v=var: self._open_gen(v)).pack(
                side="left", padx=(2, 0))
        self._readers.append((key, var.get))

    def _add_linebox(self, parent: tk.Frame, key: str, value: str, is_secret: bool) -> None:
        cleaned = _blank_if_null(normalize_code_lines(value) or value)
        self._line_values[key] = cleaned
        self._line_secret[key] = is_secret
        if is_secret:
            self._shows[key] = not bool(cleaned.strip())
        box = tk.Text(
            parent, bg=INPUT, fg=FG, insertbackground=FG,
            relief="flat", font=("Consolas", 10),
            height=self._line_height(cleaned), wrap="word", undo=True,
            highlightthickness=1, highlightbackground=BORDER,
            highlightcolor=ACCENT, padx=6, pady=4, width=36,
        )
        box.pack(side="left", fill="x", expand=True, padx=2, anchor="n")
        self._line_widgets[key] = box
        box.bind("<<Paste>>", lambda e, k=key: self._paste_codes(e, k))
        box.bind("<KeyRelease>", lambda e, k=key: self._on_line_key(e, k))
        box.bind("<Key>", lambda e, k=key: self._block_masked_type(e, k))
        box.bind("<MouseWheel>", lambda e, k=key: self._line_wheel(e, k))
        self._render_linebox(key)
        if is_secret:
            ttk.Button(parent, text="👁", style="Small.TButton", width=3,
                       command=lambda k=key: self._toggle(k)).pack(
                side="left", padx=(4, 0), anchor="n")
            ttk.Button(parent, text="🎲", style="Small.TButton", width=3,
                       command=lambda k=key: self._open_gen_line(k)).pack(
                side="left", padx=(2, 0), anchor="n")
        self._readers.append((key, lambda k=key: self._read_linebox(k)))

    @staticmethod
    def _line_height(value: str) -> int:
        return max(1, min(8, value.count("\n") + 1))

    @staticmethod
    def _mask_lines(value: str) -> str:
        lines = value.split("\n") if value else [""]
        return "\n".join("•" * 8 for _ in lines)

    def _render_linebox(self, key: str) -> None:
        box = self._line_widgets[key]
        value = self._line_values[key]
        shown = (not self._line_secret[key]) or self._shows.get(key, False)
        text = value if shown else self._mask_lines(value)
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.configure(height=self._line_height(text))

    def _read_linebox(self, key: str) -> str:
        if self._line_secret[key] and not self._shows.get(key, False):
            return self._line_values[key]
        return normalize_code_lines(self._line_widgets[key].get("1.0", "end-1c"))

    def _masked(self, key: str) -> bool:
        return self._line_secret.get(key, False) and not self._shows.get(key, False)

    def _block_masked_type(self, event: tk.Event, key: str) -> str | None:
        """Keep the dot mask intact. Ctrl+V still reaches the paste handler."""
        if not self._masked(key):
            return None
        keysym = event.keysym.lower()
        if keysym == "insert" or ((event.state & 0x4) and keysym in {"v", "c", "a"}):
            return None
        return "break"

    def _line_wheel(self, event: tk.Event, key: str) -> str | None:
        """Scroll the dialog when the box is already showing every line."""
        box = self._line_widgets[key]
        content = box.get("1.0", "end-1c").count("\n") + 1
        visible = int(box.cget("height"))
        if content > visible:
            return None
        steps = _wheel_steps(int(getattr(event, "delta", 0) or 0))
        if steps:
            self._canvas.yview_scroll(steps, "units")
        return "break"

    def _on_line_key(self, event: tk.Event, key: str) -> None:
        if self._masked(key):
            return
        box: tk.Text = event.widget
        box.configure(height=self._line_height(box.get("1.0", "end-1c")))

    def _paste_codes(self, event: tk.Event, key: str) -> str:
        box = self._line_widgets[key]
        try:
            clip = box.clipboard_get()
        except tk.TclError:
            return "break"
        pasted = normalize_code_lines(clip)
        if not pasted:
            return "break"
        if self._masked(key):
            current = self._line_values.get(key, "")
            if current.strip() in _NULL_VALS:
                merged = pasted
            else:
                merged = normalize_code_lines(current + "\n" + pasted)
            self._line_values[key] = merged
            self._shows[key] = True
            self._render_linebox(key)
            box.focus_set()
            box.mark_set("insert", "end-1c")
            return "break"
        if box.tag_ranges("sel"):
            box.delete("sel.first", "sel.last")
        elif box.get("1.0", "end-1c").strip() in _NULL_VALS:
            box.delete("1.0", "end")
        box.insert("insert", pasted)
        box.configure(height=self._line_height(box.get("1.0", "end-1c")))
        return "break"

    def _toggle(self, key: str) -> None:
        if key in self._line_widgets:
            if self._shows.get(key, False):
                self._line_values[key] = normalize_code_lines(
                    self._line_widgets[key].get("1.0", "end-1c"))
                self._shows[key] = False
            else:
                self._shows[key] = True
            self._render_linebox(key)
            return
        self._shows[key] = not self._shows.get(key, False)
        self._sec_entries[key].configure(show="" if self._shows[key] else "•")

    def _open_gen(self, var: tk.StringVar) -> None:
        def _use(pw: str) -> None:
            var.set(pw)
        PasswordGenDialog(self, on_use=_use)

    def _open_gen_line(self, key: str) -> None:
        def _use(pw: str) -> None:
            self._line_values[key] = pw
            self._shows[key] = True
            self._render_linebox(key)
        PasswordGenDialog(self, on_use=_use)

    def _save(self) -> None:
        domain = self.domain_var.get().strip()
        if not domain:
            messagebox.showwarning("VaultPass", "Domain is required.", parent=self)
            return
        lines = []
        for key, read in self._readers:
            lines.append((key, _stored_field(read())))
        self.result = SiteEntry(domain=domain, lines=lines)
        self.destroy()


class CardDialog(_ScrollDialog):
    """Add / edit a CardEntry."""

    def __init__(self, parent: tk.Tk, existing: CardEntry | None = None) -> None:
        super().__init__(parent, "Edit card" if existing else "New card", 460, 420)
        e = existing
        self._vars: dict[str, tk.StringVar] = {
            "name":      tk.StringVar(value=e.name      if e else ""),
            "card_type": tk.StringVar(value=e.card_type if e else "Debit"),
            "number":    tk.StringVar(value=e.number    if e else ""),
            "expiry":    tk.StringVar(value=e.expiry    if e else ""),
            "cvv":       tk.StringVar(value=e.cvv       if e else ""),
            "pin":       tk.StringVar(value=e.pin       if e else ""),
            "bank":      tk.StringVar(value=e.bank      if e else ""),
            "notes":     tk.StringVar(value=e.notes     if e else ""),
        }
        self._row("Card label (nickname)",  self._vars["name"])
        self._dropdown("Card type", self._vars["card_type"],
                       ["Debit", "Credit", "Prepaid", "Gift", "Other"])
        self._row("Card number",            self._vars["number"], show="•")
        self._row("Expiry  (MM/YY)",        self._vars["expiry"])
        more = self._more_body(any(
            self._vars[k].get().strip() for k in ("cvv", "pin", "bank", "notes")))
        self._row("CVV / Security code",    self._vars["cvv"],    show="•", parent=more)
        self._row("PIN",                    self._vars["pin"],    show="•", parent=more)
        self._row("Bank / Issuer",          self._vars["bank"], parent=more)
        self._row("Notes",                  self._vars["notes"], parent=more)
        self._add_save_cancel(self._save)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _save(self) -> None:
        name = self._vars["name"].get().strip()
        if not name:
            messagebox.showwarning("VaultPass", "Card label is required.", parent=self)
            return
        self.result = CardEntry(
            name=name,
            card_type=self._vars["card_type"].get(),
            number=self._vars["number"].get().strip().replace(" ", "").replace("-", ""),
            expiry=self._vars["expiry"].get().strip(),
            cvv=self._vars["cvv"].get().strip(),
            pin=self._vars["pin"].get().strip(),
            bank=self._vars["bank"].get().strip(),
            notes=self._vars["notes"].get().strip(),
        )
        self.destroy()


class AddressDialog(_ScrollDialog):
    """Add / edit an AddressEntry."""

    def __init__(self, parent: tk.Tk, existing: AddressEntry | None = None) -> None:
        super().__init__(parent, "Edit address" if existing else "New address", 460, 420)
        e = existing
        self._vars: dict[str, tk.StringVar] = {
            "label":   tk.StringVar(value=e.label   if e else "Home"),
            "line1":   tk.StringVar(value=e.line1   if e else ""),
            "line2":   tk.StringVar(value=e.line2   if e else ""),
            "city":    tk.StringVar(value=e.city    if e else ""),
            "state":   tk.StringVar(value=e.state   if e else ""),
            "zipcode": tk.StringVar(value=e.zipcode if e else ""),
            "country": tk.StringVar(value=e.country if e else ""),
            "notes":   tk.StringVar(value=e.notes   if e else ""),
        }
        self._dropdown("Label", self._vars["label"],
                       ["Home", "Work", "Billing", "Shipping", "Other"])
        self._row("Street address (line 1)",  self._vars["line1"])
        self._row("City",    self._vars["city"])
        self._row("State / Province", self._vars["state"])
        self._row("ZIP / Postal code", self._vars["zipcode"])
        more = self._more_body(any(
            self._vars[k].get().strip() for k in ("line2", "country", "notes")))
        self._row("Apt / Unit / Suite (line 2)", self._vars["line2"], parent=more)
        self._row("Country", self._vars["country"], parent=more)
        self._row("Notes",   self._vars["notes"], parent=more)
        self._add_save_cancel(self._save)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _save(self) -> None:
        line1 = self._vars["line1"].get().strip()
        if not line1:
            messagebox.showwarning("VaultPass", "Street address is required.", parent=self)
            return
        self.result = AddressEntry(
            label=self._vars["label"].get().strip() or "Address",
            line1=line1,
            line2=self._vars["line2"].get().strip(),
            city=self._vars["city"].get().strip(),
            state=self._vars["state"].get().strip(),
            zipcode=self._vars["zipcode"].get().strip(),
            country=self._vars["country"].get().strip(),
            notes=self._vars["notes"].get().strip(),
        )
        self.destroy()


class LoginGroupDialog(_ScrollDialog):
    """Add / edit a LoginGroup."""

    def __init__(self, parent: tk.Tk, existing: LoginGroup | None = None) -> None:
        super().__init__(parent, "Edit login group" if existing else "New login group",
                         480, 480)
        e = existing
        self._via_var   = tk.StringVar(value=e.via   if e else "")
        self._email_var = tk.StringVar(value=e.email if e else "")
        self._notes_var = tk.StringVar(value=e.notes if e else "")
        self._row("Provider / method  (e.g. Apple, Google, Email)",
                  self._via_var)
        self._row("Email / account used", self._email_var)
        tk.Label(self.inner, text="Sites that use this login  (one per line)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(
            anchor="w", pady=(8, 1))
        self._sites_txt = tk.Text(self.inner, bg=INPUT, fg=FG,
                                  insertbackground=FG, relief="flat",
                                  font=("Segoe UI", 10), height=6, wrap="word",
                                  bd=0, highlightthickness=1,
                                  highlightbackground=BORDER,
                                  highlightcolor=ACCENT)
        if e:
            self._sites_txt.insert("1.0", "\n".join(e.sites))
        self._sites_txt.pack(fill="x", padx=2)
        more = self._more_body(bool(self._notes_var.get().strip()))
        self._row("Notes", self._notes_var, parent=more)
        self._add_save_cancel(self._save)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _save(self) -> None:
        via = self._via_var.get().strip()
        if not via:
            messagebox.showwarning("VaultPass", "Provider name is required.", parent=self)
            return
        raw_sites = self._sites_txt.get("1.0", "end-1c")
        sites = [s.strip() for s in raw_sites.splitlines() if s.strip()]
        self.result = LoginGroup(
            via=via, email=self._email_var.get().strip(),
            sites=sites, notes=self._notes_var.get().strip(),
        )
        self.destroy()


class ImageDialog(_ScrollDialog):
    """Add / edit an ImageEntry (pick file + store base64)."""

    CATEGORIES = ["ID", "Card", "License", "Passport", "Insurance",
                  "Document", "Screenshot", "Other"]

    def __init__(self, parent: tk.Tk, existing: ImageEntry | None = None) -> None:
        super().__init__(parent, "Edit image" if existing else "Add image", 460, 340)
        self._data_b64 = existing.data_b64 if existing else ""
        self._mime     = existing.mime     if existing else "image/png"
        e = existing
        self._name_var  = tk.StringVar(value=e.name     if e else "")
        self._cat_var   = tk.StringVar(value=e.category if e else "ID")
        self._notes_var = tk.StringVar(value=e.notes    if e else "")

        self._row("Image name / label", self._name_var)
        self._dropdown("Category", self._cat_var, self.CATEGORIES)

        # pick file button + status label
        pick_row = tk.Frame(self.inner, bg=PANEL)
        pick_row.pack(fill="x", pady=(8, 2))
        tk.Button(pick_row, text="📂 Pick image file…",
                  bg=ACCENT, fg="white", relief="flat",
                  font=("Segoe UI", 9), activebackground=ACTH,
                  cursor="hand2", bd=0, padx=10, pady=4,
                  command=self._pick_file).pack(side="left")
        self._file_lbl = tk.Label(pick_row,
                                  text="(loaded)" if self._data_b64 else "(no file)",
                                  bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        self._file_lbl.pack(side="left", padx=(8, 0))

        # preview
        self._preview_lbl = tk.Label(self.inner, bg=PANEL)
        self._preview_lbl.pack(pady=(4, 0))
        if self._data_b64:
            self._show_preview()

        self._row("Notes", self._notes_var)
        self._add_save_cancel(self._save)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _pick_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Pick image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                       ("All", "*.*")],
            parent=self,
        )
        if not path:
            return
        p = Path(path)
        raw = p.read_bytes()
        kb = len(raw) // 1024
        if kb > MAX_IMAGE_KB:
            if not messagebox.askyesno(
                "Large image",
                f"Image is {kb} KB.  It will be stored inside the encrypted vault.\n"
                "Continue?",
                parent=self,
            ):
                return
        # determine mime
        ext = p.suffix.lower()
        self._mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                      ".gif": "image/gif",  ".bmp": "image/bmp",
                      ".webp": "image/webp"}.get(ext, "image/png")
        if not self._name_var.get():
            self._name_var.set(p.stem)
        self._data_b64 = base64.b64encode(raw).decode("ascii")
        self._file_lbl.config(text=f"{p.name}  ({kb} KB)", fg=GREEN)
        self._show_preview()

    def _show_preview(self) -> None:
        if not self._data_b64:
            return
        try:
            raw  = base64.b64decode(self._data_b64)
            if PIL_OK:
                img = Image.open(io.BytesIO(raw))
                img.thumbnail((320, 180))
                self._photo = ImageTk.PhotoImage(img)
            else:
                self._photo = tk.PhotoImage(data=self._data_b64)
            self._preview_lbl.config(image=self._photo)
        except Exception:
            self._preview_lbl.config(text="(preview unavailable)", fg=MUTED)

    def _save(self) -> None:
        name = self._name_var.get().strip()
        if not name:
            messagebox.showwarning("VaultPass", "Image name is required.", parent=self)
            return
        if not self._data_b64:
            messagebox.showwarning("VaultPass", "Please pick an image file.", parent=self)
            return
        self.result = ImageEntry(
            name=name, category=self._cat_var.get(),
            mime=self._mime, data_b64=self._data_b64,
            notes=self._notes_var.get().strip(),
        )
        self.destroy()


class PasswordGenDialog(tk.Toplevel):
    """
    Standalone password generator built on the pwdgen.py algorithm.

    Parameters
    ----------
    on_use : optional callable(str) — if supplied, a "✓ Use" button appears
             that calls on_use(password) and closes the dialog.
    """

    HISTORY_MAX = 8

    def __init__(self, parent: tk.Widget, on_use=None) -> None:
        super().__init__(parent)
        self.configure(bg=BG)
        self.title("Password Generator")
        self.geometry("460x560")
        self.resizable(False, True)
        self.grab_set()
        self._on_use      = on_use
        self._history:  list[str] = []
        self._current   = ""
        self._show_pw   = False
        self._build()
        self._generate()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    # ── build ─────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # ── password display box ───────────────────────────────────────────
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=16, pady=(14, 4))

        tk.Label(top, text="Generated password", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w")

        pw_wrap = tk.Frame(top, bg=INPUT, highlightthickness=1,
                           highlightbackground=BORDER, highlightcolor=ACCENT)
        pw_wrap.pack(fill="x", pady=(4, 0))

        self._pw_var = tk.StringVar()
        self._pw_entry = tk.Entry(
            pw_wrap, textvariable=self._pw_var,
            bg=INPUT, fg=GREEN, insertbackground=FG,
            relief="flat", font=("Consolas", 13, "bold"),
            show="•", state="readonly", readonlybackground=INPUT,
            bd=0, highlightthickness=0)
        self._pw_entry.pack(side="left", fill="x", expand=True, ipady=10, padx=(8, 0))

        tk.Button(pw_wrap, text="👁", bg=INPUT, fg=MUTED,
                  relief="flat", font=("Segoe UI", 11),
                  activebackground=INPUT, activeforeground=FG,
                  cursor="hand2", bd=0, padx=6,
                  command=self._toggle_show).pack(side="right")

        # strength bar
        self._strength_var = tk.StringVar(value="")
        self._strength_lbl = tk.Label(top, textvariable=self._strength_var,
                                      bg=BG, font=("Segoe UI", 8))
        self._strength_lbl.pack(anchor="w", pady=(4, 0))

        # ── action row ─────────────────────────────────────────────────────
        act = tk.Frame(top, bg=BG)
        act.pack(fill="x", pady=(8, 4))
        tk.Button(act, text="🔄 Regenerate", bg=ACCENT, fg="white",
                  relief="flat", font=("Segoe UI", 9, "bold"),
                  activebackground=ACTH, activeforeground="white",
                  cursor="hand2", bd=0, padx=12, pady=5,
                  command=self._generate).pack(side="left")
        tk.Button(act, text="Copy", bg=INPUT, fg=FG,
                  relief="flat", font=("Segoe UI", 9),
                  activebackground=BORDER, activeforeground=FG,
                  cursor="hand2", bd=0, padx=12, pady=5,
                  command=lambda: self._copy_val(self._current)).pack(
            side="left", padx=(8, 0))
        if self._on_use:
            tk.Button(act, text="✓ Use this password", bg=GREEN, fg=BG,
                      relief="flat", font=("Segoe UI", 9, "bold"),
                      activebackground="#85c485", activeforeground=BG,
                      cursor="hand2", bd=0, padx=12, pady=5,
                      command=lambda: self._use(self._current)).pack(side="right")

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(4, 0))

        # ── options panel ──────────────────────────────────────────────────
        opts = tk.Frame(self, bg=BG)
        opts.pack(fill="x", padx=16, pady=8)

        # length slider
        len_row = tk.Frame(opts, bg=BG)
        len_row.pack(fill="x", pady=(0, 6))
        tk.Label(len_row, text="Length", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), width=12, anchor="w").pack(side="left")
        self._len_var = tk.IntVar(value=18)
        self._len_lbl = tk.Label(len_row, text="18", bg=BG, fg=FG,
                                  font=("Segoe UI", 9, "bold"), width=3)
        self._len_lbl.pack(side="right")
        ttk.Scale(len_row, from_=6, to=64, variable=self._len_var,
                  orient="horizontal",
                  command=lambda _: self._on_opt()).pack(
            side="left", fill="x", expand=True, padx=(8, 0))

        # character-type checkboxes
        self._use_upper   = tk.BooleanVar(value=True)
        self._use_lower   = tk.BooleanVar(value=True)
        self._use_digits  = tk.BooleanVar(value=True)
        self._use_symbols = tk.BooleanVar(value=True)
        cb_row = tk.Frame(opts, bg=BG)
        cb_row.pack(fill="x", pady=(0, 6))
        for label, var in [
            ("A-Z",  self._use_upper),
            ("a-z",  self._use_lower),
            ("0-9",  self._use_digits),
            ("!@#",  self._use_symbols),
        ]:
            tk.Checkbutton(cb_row, text=label, variable=var,
                           bg=BG, fg=FG, selectcolor=INPUT,
                           activebackground=BG, activeforeground=FG,
                           font=("Segoe UI", 9), cursor="hand2",
                           command=self._on_opt).pack(side="left", padx=(0, 12))

        # exclude characters
        ex_row = tk.Frame(opts, bg=BG)
        ex_row.pack(fill="x", pady=(0, 6))
        tk.Label(ex_row, text="Exclude chars", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), width=12, anchor="w").pack(side="left")
        self._excl_var = tk.StringVar(value="")
        tk.Entry(ex_row, textvariable=self._excl_var,
                 bg=INPUT, fg=FG, insertbackground=FG,
                 relief="flat", font=("Consolas", 10), width=20,
                 bd=0, highlightthickness=1,
                 highlightbackground=BORDER,
                 highlightcolor=ACCENT).pack(side="left", padx=(8, 0), ipady=3)
        tk.Label(ex_row, text="e.g. 0O1lI", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left", padx=(6, 0))
        self._excl_var.trace_add("write", lambda *_: self._on_opt())

        # presets
        pre_row = tk.Frame(opts, bg=BG)
        pre_row.pack(fill="x")
        tk.Label(pre_row, text="Presets", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), width=12, anchor="w").pack(side="left")
        for name, cfg in [
            ("Strong 18",   dict(n=18, U=True,  L=True,  D=True,  S=True)),
            ("Alphanum 14", dict(n=14, U=True,  L=True,  D=True,  S=False)),
            ("PIN 6",       dict(n=6,  U=False, L=False, D=True,  S=False)),
            ("Symbols 24",  dict(n=24, U=True,  L=True,  D=True,  S=True)),
        ]:
            tk.Button(pre_row, text=name, bg=PANEL, fg=FG,
                      relief="flat", font=("Segoe UI", 8),
                      activebackground=ACCENT, activeforeground="white",
                      cursor="hand2", bd=0, padx=6, pady=2,
                      command=lambda c=cfg: self._preset(c)).pack(
                side="left", padx=(6, 0))

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(4, 0))

        # ── history ────────────────────────────────────────────────────────
        hist_outer = tk.Frame(self, bg=BG)
        hist_outer.pack(fill="both", expand=True, padx=16, pady=(8, 10))
        tk.Label(hist_outer, text="Recent  (click to copy or use)",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w")
        self._hist_frame = tk.Frame(hist_outer, bg=BG)
        self._hist_frame.pack(fill="x", pady=(4, 0))

    # ── generation core (same algorithm as pwdgen.py) ─────────────────────

    def _generate(self, add_to_history: bool = True) -> None:
        import secrets as _sec, string as _str

        length  = self._len_var.get()
        exclude = self._excl_var.get()

        def filt(chars: str) -> str:
            return "".join(c for c in chars if c not in exclude)

        pools:     list[str] = []
        guaranteed: list[str] = []

        for flag, chars in [
            (self._use_upper.get(),   _str.ascii_uppercase),
            (self._use_lower.get(),   _str.ascii_lowercase),
            (self._use_digits.get(),  _str.digits),
            (self._use_symbols.get(), _str.punctuation),
        ]:
            if flag:
                c = filt(chars)
                if c:
                    pools.append(c)
                    guaranteed.append(_sec.choice(c))

        if not pools:
            self._pw_var.set("(select a character type)")
            self._strength_var.set("")
            return

        pool      = "".join(pools)
        remaining = [_sec.choice(pool) for _ in range(max(0, length - len(guaranteed)))]
        final     = guaranteed + remaining
        _sec.SystemRandom().shuffle(final)
        pw = "".join(final)

        self._current = pw
        self._pw_var.set(pw)
        self._pw_entry.config(show="" if self._show_pw else "•")
        self._update_strength(pw)

        if add_to_history and pw:
            self._history.insert(0, pw)
            self._history = self._history[:self.HISTORY_MAX]
            self._rebuild_history()

    def _on_opt(self) -> None:
        v = self._len_var.get()
        self._len_lbl.config(text=str(v))
        self._generate(add_to_history=False)

    def _preset(self, cfg: dict) -> None:
        self._len_var.set(cfg["n"])
        self._use_upper.set(cfg["U"])
        self._use_lower.set(cfg["L"])
        self._use_digits.set(cfg["D"])
        self._use_symbols.set(cfg["S"])
        self._len_lbl.config(text=str(cfg["n"]))
        self._generate()

    # ── strength meter ─────────────────────────────────────────────────────

    def _update_strength(self, pw: str) -> None:
        if not pw or "(select" in pw:
            self._strength_var.set("")
            return
        score = sum([
            len(pw) >= 12,
            len(pw) >= 18,
            any(c.isupper()  for c in pw),
            any(c.islower()  for c in pw),
            any(c.isdigit()  for c in pw),
            any(not c.isalnum() for c in pw),
        ])
        label, col = [
            ("Very Weak",   DANGER),
            ("Weak",        DANGER),
            ("Fair",        YELLOW),
            ("Moderate",    YELLOW),
            ("Strong",      GREEN),
            ("Strong",      GREEN),
            ("Very Strong", GREEN),
        ][min(score, 6)]
        bar = "█" * score + "░" * (6 - score)
        self._strength_var.set(f"Strength  {bar}  {label}  ({len(pw)} chars)")
        self._strength_lbl.config(fg=col)

    # ── history ────────────────────────────────────────────────────────────

    def _rebuild_history(self) -> None:
        for w in self._hist_frame.winfo_children():
            w.destroy()
        for pw in self._history:
            row = tk.Frame(self._hist_frame, bg=BG)
            row.pack(fill="x", pady=1)
            disp = pw if self._show_pw else "••••••••"
            tk.Label(row, text=disp, bg=BG, fg=MUTED,
                     font=("Consolas", 8), width=28, anchor="w").pack(side="left")
            tk.Button(row, text="Copy", bg=PANEL, fg=FG,
                      relief="flat", font=("Segoe UI", 7),
                      activebackground=ACCENT, activeforeground="white",
                      cursor="hand2", bd=0, padx=6, pady=1,
                      command=lambda v=pw: self._copy_val(v)).pack(
                side="left", padx=(4, 0))
            if self._on_use:
                tk.Button(row, text="Use", bg=PANEL, fg=FG,
                          relief="flat", font=("Segoe UI", 7),
                          activebackground=GREEN, activeforeground=BG,
                          cursor="hand2", bd=0, padx=6, pady=1,
                          command=lambda v=pw: self._use(v)).pack(
                    side="left", padx=(2, 0))

    def _toggle_show(self) -> None:
        self._show_pw = not self._show_pw
        self._pw_entry.config(show="" if self._show_pw else "•")
        self._rebuild_history()

    def _copy_val(self, val: str) -> None:
        if not val or "(select" in val:
            return
        app = self.master
        while app is not None and not callable(getattr(app, "_copy", None)):
            app = getattr(app, "master", None)
        if app is not None:
            app._copy(val)
            return
        self.clipboard_clear()
        self.clipboard_append(val)
        self.update()

    def _use(self, val: str) -> None:
        if val and self._on_use and "(select" not in val:
            self._on_use(val)
            self.destroy()


class ChangePwDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, current_pw: str) -> None:
        super().__init__(parent)
        self.configure(bg=BG)
        self.title("Change master password")
        self.geometry("400x260")
        self.resizable(False, False)
        self.grab_set()
        self.result: str | None = None
        self._cpw = current_pw
        self._build()

    def _build(self) -> None:
        f = ttk.Frame(self, padding=20); f.pack(fill="both", expand=True)
        ttk.Label(f, text="Current password").pack(anchor="w")
        self._cur = ttk.Entry(f, show="•"); self._cur.pack(fill="x", pady=(2, 12))
        ttk.Label(f, text="New password").pack(anchor="w")
        self._new = ttk.Entry(f, show="•"); self._new.pack(fill="x", pady=(2, 4))
        ttk.Label(f, text="Confirm new password").pack(anchor="w")
        self._conf = ttk.Entry(f, show="•"); self._conf.pack(fill="x", pady=(2, 16))
        row = ttk.Frame(f); row.pack(fill="x")
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="right", padx=(6,0))
        ttk.Button(row, text="Change", style="Accent.TButton",
                   command=self._change).pack(side="right")
        self._cur.focus()

    def _change(self) -> None:
        if self._cur.get() != self._cpw:
            messagebox.showerror("VaultPass", "Current password incorrect.", parent=self); return
        pw = self._new.get()
        if len(pw) < 4:
            messagebox.showwarning("VaultPass", "New password must be ≥ 4 chars.", parent=self); return
        if pw != self._conf.get():
            messagebox.showerror("VaultPass", "Passwords do not match.", parent=self); return
        self.result = pw; self.destroy()


# ── settings ──────────────────────────────────────────────────────────────────

class SettingsDialog(tk.Toplevel):
    """Edit persistent UI settings (timeouts, autofill default, idle lock)."""

    def __init__(self, parent: "VaultApp", settings: VaultSettings) -> None:
        super().__init__(parent)
        self.configure(bg=BG)
        self.title("Settings")
        self.geometry("440x490")
        self.resizable(False, False)
        self.grab_set()
        self.transient(parent)
        self.result: VaultSettings | None = None
        self._src = settings
        self._build()

    def _build(self) -> None:
        pad = tk.Frame(self, bg=BG)
        pad.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(pad, text="Settings", bg=BG, fg=FG,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w")
        tk.Label(pad, text="Stored next to the app — not inside the vault.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 12))

        self._clip_var = tk.IntVar(value=self._src.clip_clear_secs)
        self._hud_var  = tk.IntVar(value=self._src.hud_hide_secs)
        self._idle_var = tk.StringVar(value=IDLE_LOCK_LABELS.get(
            self._src.idle_lock_secs, IDLE_LOCK_LABELS[600]))
        self._af_var   = tk.BooleanVar(value=self._src.autofill_enabled)
        self._blur_var = tk.BooleanVar(value=self._src.blur_secrets)

        self._spin(pad, "Clipboard auto-clear (seconds)", self._clip_var, 5, 300)
        self._spin(pad, "Autofill HUD auto-hide (seconds)", self._hud_var, 5, 120)

        tk.Label(pad, text="Idle auto-lock", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(10, 2))
        idle = ttk.Combobox(
            pad, textvariable=self._idle_var, state="readonly",
            values=[IDLE_LOCK_LABELS[s] for s in IDLE_LOCK_CHOICES], width=28)
        idle.pack(anchor="w", fill="x")
        tk.Label(pad, text="Locks and wipes in-memory vault data after inactivity.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 8))

        tk.Checkbutton(
            pad, text="Enable AutoFill HUD by default",
            variable=self._af_var, bg=BG, fg=FG, selectcolor=INPUT,
            activebackground=BG, activeforeground=FG,
            font=("Segoe UI", 10), cursor="hand2",
        ).pack(anchor="w", pady=(4, 4))
        tk.Checkbutton(
            pad, text="Blur secrets until revealed  (passwords, seeds, recovery, CVV)",
            variable=self._blur_var, bg=BG, fg=FG, selectcolor=INPUT,
            activebackground=BG, activeforeground=FG,
            font=("Segoe UI", 10), cursor="hand2",
        ).pack(anchor="w", pady=(0, 8))

        if self._src.last_vault_path:
            tk.Label(pad, text=f"Last vault:\n{self._src.last_vault_path}",
                     bg=BG, fg=MUTED, font=("Segoe UI", 8),
                     wraplength=400, justify="left").pack(anchor="w", pady=(4, 0))

        bar = tk.Frame(pad, bg=BG)
        bar.pack(fill="x", pady=(18, 0))
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Save", style="Accent.TButton",
                   command=self._save).pack(side="right", padx=(0, 8))

    def _spin(self, parent: tk.Widget, label: str, var: tk.IntVar,
              lo: int, hi: int) -> None:
        tk.Label(parent, text=label, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 2))
        ttk.Spinbox(parent, from_=lo, to=hi, textvariable=var,
                    width=10, increment=5).pack(anchor="w")

    def _save(self) -> None:
        try:
            clip = int(self._clip_var.get())
            hud = int(self._hud_var.get())
        except (tk.TclError, ValueError, TypeError):
            messagebox.showwarning("Settings", "Enter valid numbers for the timeouts.",
                                   parent=self)
            return
        idle_secs = 600
        for secs, label in IDLE_LOCK_LABELS.items():
            if label == self._idle_var.get():
                idle_secs = secs
                break
        self.result = VaultSettings(
            clip_clear_secs=clip,
            hud_hide_secs=hud,
            idle_lock_secs=idle_secs,
            autofill_enabled=self._af_var.get(),
            blur_secrets=self._blur_var.get(),
            last_vault_path=self._src.last_vault_path,
            totp_import_offered=self._src.totp_import_offered,
            home_notice_seen=self._src.home_notice_seen,
        ).clamp()
        self.destroy()


class TotpDialog(_ScrollDialog):
    """Add / edit a TOTP account stored in the vault."""

    def __init__(self, parent: tk.Tk, existing: TotpAccount | None = None) -> None:
        super().__init__(parent, "Edit 2FA" if existing else "New 2FA account", 480, 560)
        e = existing
        self._account_id = e.id if e else ""
        self._vars: dict[str, tk.StringVar] = {
            "issuer":    tk.StringVar(value=e.issuer if e else ""),
            "label":     tk.StringVar(value=e.label if e else ""),
            "category":  tk.StringVar(value=e.category if e else ""),
            "secret":    tk.StringVar(value=encode_secret(e.secret) if e and e.secret else ""),
            "uri":       tk.StringVar(),
            "algorithm": tk.StringVar(value=e.algorithm if e else "SHA1"),
            "period":    tk.StringVar(value=str(e.period_seconds if e else 30)),
            "digits":    tk.StringVar(value=str(e.digits if e else 6)),
        }
        self._row("Issuer  (GitHub, Google, …)", self._vars["issuer"])
        self._row("Account name", self._vars["label"])
        self._row("Category", self._vars["category"])
        self._secret_row()
        tk.Label(self.inner, text="Or paste an otpauth:// link",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 1))
        uri = ttk.Entry(self.inner, textvariable=self._vars["uri"])
        uri.pack(fill="x", padx=2)
        self._vars["uri"].trace_add("write", lambda *_: self._apply_uri())
        self._dropdown("Algorithm", self._vars["algorithm"], ["SHA1", "SHA256", "SHA512"])
        self._dropdown("Period (seconds)", self._vars["period"], ["30", "60"])
        self._dropdown("Digits", self._vars["digits"], ["6", "7", "8"])
        self._add_save_cancel(self._save)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _secret_row(self) -> None:
        tk.Label(self.inner, text="Secret  (Base32)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 1))
        row = tk.Frame(self.inner, bg=PANEL)
        row.pack(fill="x")
        self._secret_entry = ttk.Entry(row, textvariable=self._vars["secret"], show="•")
        self._secret_entry.pack(side="left", fill="x", expand=True, padx=2)
        self._secret_shown = False
        ttk.Button(row, text="👁", style="Small.TButton", width=3,
                   command=self._toggle_secret).pack(side="left", padx=(4, 0))

    def _toggle_secret(self) -> None:
        self._secret_shown = not self._secret_shown
        self._secret_entry.configure(show="" if self._secret_shown else "•")

    def _apply_uri(self) -> None:
        raw = self._vars["uri"].get().strip()
        if not raw.lower().startswith("otpauth://"):
            return
        try:
            account = parse_otpauth_uri(raw)
        except ValueError:
            return
        self._vars["issuer"].set(account.issuer)
        self._vars["label"].set(account.label)
        self._vars["secret"].set(encode_secret(account.secret))
        self._vars["algorithm"].set(account.algorithm)
        self._vars["period"].set(str(account.period_seconds))
        self._vars["digits"].set(str(account.digits))

    def _save(self) -> None:
        issuer = self._vars["issuer"].get().strip()
        label = self._vars["label"].get().strip()
        if not issuer and not label:
            messagebox.showwarning(
                "VaultPass", "Issuer or account name is required.", parent=self)
            return
        secret_text = self._vars["secret"].get().strip()
        if not secret_text:
            messagebox.showwarning("VaultPass", "Secret is required.", parent=self)
            return
        try:
            secret = decode_secret(secret_text)
            period = int(self._vars["period"].get())
            digits = int(self._vars["digits"].get())
            algorithm = self._vars["algorithm"].get().strip().upper()
            draft = TotpAccount(
                id=self._account_id,
                issuer=issuer,
                label=label,
                secret=secret,
                algorithm=algorithm,
                period_seconds=period,
                digits=digits,
                category=self._vars["category"].get().strip(),
            )
            current_code(draft, now=0)
        except ValueError as ex:
            messagebox.showwarning("VaultPass", str(ex), parent=self)
            return
        self.result = draft
        self.destroy()


# ── main app ──────────────────────────────────────────────────────────────────

class _RowList(tk.Frame):
    """List of name + muted second line. The wheel scrolls the canvas."""

    def __init__(self, parent: tk.Widget, on_select, on_context, on_open) -> None:
        super().__init__(parent, bg=SIDE)
        self._on_select = on_select
        self._on_context = on_context
        self._on_open = on_open
        self._selected = -1
        self._rows: list[tk.Frame] = []
        self._canvas = tk.Canvas(self, bg=SIDE, highlightthickness=0, bd=0)
        self._sb = ttk.Scrollbar(self, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._sb.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._inner = tk.Frame(self._canvas, bg=SIDE)
        self._win = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", self._sync)
        self._canvas.bind("<Configure>", self._fit_width)
        self._canvas.bind("<Up>", lambda _e: self._nudge(-1))
        self._canvas.bind("<Down>", lambda _e: self._nudge(1))
        self._canvas.bind("<Return>", lambda _e: self._on_open())

    def _sync(self, _e: tk.Event | None = None) -> None:
        bbox = self._canvas.bbox("all")
        self._canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
        if not bbox:
            if self._sb.winfo_ismapped():
                self._sb.pack_forget()
            return
        content_h = bbox[3] - bbox[1]
        if content_h <= self._canvas.winfo_height() + 2:
            if self._sb.winfo_ismapped():
                self._sb.pack_forget()
        elif not self._sb.winfo_ismapped():
            self._sb.pack(side="right", fill="y")

    def _fit_width(self, event: tk.Event) -> None:
        self._canvas.itemconfig(self._win, width=event.width)
        self._sync()

    def focus(self) -> None:
        self._canvas.focus_set()

    def size(self) -> int:
        return len(self._rows)

    def delete(self, first: int | str, last: str | None = None) -> None:
        if first == 0 and last in (tk.END, "end"):
            for row in self._rows:
                row.destroy()
            self._rows.clear()
            self._selected = -1
            self._sync()

    def insert(self, _index: str, title: str, subtitle: str = "", fg: str = FG) -> None:
        index = len(self._rows)
        row = tk.Frame(self._inner, bg=SIDE, cursor="hand2")
        row.pack(fill="x", padx=4, pady=1)
        row._row_index = index  # type: ignore[attr-defined]
        row._title_fg = fg  # type: ignore[attr-defined]
        title_lbl = tk.Label(
            row, text=title, bg=SIDE, fg=fg, anchor="w", justify="left",
            font=("Segoe UI", 10), wraplength=280, cursor="hand2",
        )
        title_lbl.pack(fill="x", padx=(8, 6), pady=(5, 0 if subtitle else 5))
        sub_lbl = None
        if subtitle:
            sub_lbl = tk.Label(
                row, text=subtitle, bg=SIDE, fg=MUTED, anchor="w", justify="left",
                font=("Segoe UI", 8), wraplength=280, cursor="hand2",
            )
            sub_lbl.pack(fill="x", padx=(8, 6), pady=(0, 5))
        row._title_lbl = title_lbl  # type: ignore[attr-defined]
        row._sub_lbl = sub_lbl  # type: ignore[attr-defined]
        widgets = [row, title_lbl] + ([sub_lbl] if sub_lbl is not None else [])
        for widget in widgets:
            widget._row_index = index  # type: ignore[attr-defined]
            widget.bind("<Button-1>", lambda _e, i=index: self._click(i))
            widget.bind("<Double-Button-1>", lambda _e: self._on_open())
            widget.bind("<Button-3>", self._context)
        self._rows.append(row)

    def itemconfig(self, index: int, fg: str = FG) -> None:
        if 0 <= index < len(self._rows):
            self._rows[index]._title_fg = fg  # type: ignore[attr-defined]
            if index != self._selected:
                self._rows[index]._title_lbl.configure(fg=fg)  # type: ignore[attr-defined]

    def _paint(self, index: int) -> None:
        if index < 0 or index >= len(self._rows):
            return
        row = self._rows[index]
        on = index == self._selected
        bg = ACCENT if on else SIDE
        title_fg = "white" if on else row._title_fg  # type: ignore[attr-defined]
        sub_fg = "#e6e1f8" if on else MUTED
        row.configure(bg=bg)
        row._title_lbl.configure(bg=bg, fg=title_fg)  # type: ignore[attr-defined]
        sub = row._sub_lbl  # type: ignore[attr-defined]
        if sub is not None:
            sub.configure(bg=bg, fg=sub_fg)

    def selection_clear(self, *_args: object) -> None:
        prev = self._selected
        self._selected = -1
        if prev >= 0:
            self._paint(prev)

    def selection_set(self, index: int) -> None:
        if index < 0 or index >= len(self._rows):
            return
        prev = self._selected
        self._selected = index
        if prev >= 0 and prev != index:
            self._paint(prev)
        self._paint(index)

    def activate(self, index: int) -> None:
        self.selection_set(index)

    def curselection(self) -> tuple[int, ...]:
        return (self._selected,) if self._selected >= 0 else ()

    def see(self, index: int) -> None:
        if index < 0 or index >= len(self._rows):
            return
        self.update_idletasks()
        row = self._rows[index]
        total = max(self._inner.winfo_height(), 1)
        view = self._canvas.winfo_height()
        if total <= view:
            self._canvas.yview_moveto(0)
            return
        top = max(0, row.winfo_y() - 8)
        self._canvas.yview_moveto(top / total)

    def index_at(self, event: tk.Event) -> int:
        widget = event.widget
        while widget is not None and widget is not self:
            index = getattr(widget, "_row_index", None)
            if index is not None:
                return int(index)
            widget = getattr(widget, "master", None)
        return -1

    def _click(self, index: int) -> None:
        self.selection_set(index)
        self._canvas.focus_set()
        self._on_select()

    def _context(self, event: tk.Event) -> None:
        self._on_context(event)

    def _nudge(self, delta: int) -> str:
        count = len(self._rows)
        if not count:
            return "break"
        cur = self._selected
        nxt = 0 if cur < 0 else max(0, min(count - 1, cur + delta))
        self.selection_set(nxt)
        self.see(nxt)
        self._on_select()
        return "break"


class VaultApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        apply_theme(self)
        self.title(APP_NAME)
        self.geometry("1120x720")
        self.minsize(860, 540)

        self._settings = load_settings()
        self._vault_path, retarget = resolve_startup_vault(self._settings.last_vault_path)
        if retarget:
            self._settings.last_vault_path = str(self._vault_path)
            try:
                save_settings(self._settings)
            except OSError:
                pass
        self._vault_path_var = tk.StringVar(value=str(self._vault_path))
        self._master_pw: str | None = None
        self._preamble    = ""
        self._idle_job: str | None = None
        self._clip_job: str | None = None
        self._clip_left = 0
        self._unlock_show = False

        # data stores per tab
        self._passwords: list[SiteEntry]    = []
        self._totp:      list[TotpAccount]  = []
        self._cards:     list[CardEntry]    = []
        self._addresses: list[AddressEntry] = []
        self._logins:    list[LoginGroup]   = []
        self._images:    list[ImageEntry]   = []
        self._totp_job: str | None = None

        self._active_tab  = "passwords"
        self._filtered:   list[int] = []
        self._sel_idx:    int = -1
        self._sort_mode   = "az"
        self._shows:      dict[str, bool] = {}
        self._photo_ref = None

        self._tab_btns:   dict[str, tk.Button] = {}
        self._listboxes:  dict[str, _RowList] = {}
        self._list_frames: dict[str, tk.Frame]  = {}

        # autofill subsystem (created on first unlock)
        self._watcher: BrowserWatcher | None = None
        self._hud:     AutofillHUD    | None = None
        self._autofill_enabled = self._settings.autofill_enabled

        self._main_frame = None
        self._build_menu()
        self._unlock_frame = self._build_unlock_screen()
        self._show_unlock()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind_all("<KeyPress>",    self._on_activity, add="+")
        self.bind_all("<ButtonPress>", self._on_activity, add="+")
        # The built-in wheel binding only moves the focused widget, and a
        # trackpad tick smaller than 120 moves it by zero. Handle it here.
        for kind in ("Listbox", "Text", "Canvas"):
            self.bind_class(kind, "<MouseWheel>", lambda _e: None)
        self.bind_all("<MouseWheel>", self._on_global_wheel)

    # ── properties ────────────────────────────────────────────────────────

    def _store(self) -> list:
        """Return the list for the active tab."""
        return {
            "passwords": self._passwords,
            "totp":      self._totp,
            "cards":     self._cards,
            "addresses": self._addresses,
            "logins":    self._logins,
            "images":    self._images,
        }[self._active_tab]

    # ── menu ──────────────────────────────────────────────────────────────

    def _build_menu(self) -> None:
        bar = tk.Menu(self, bg=PANEL, fg=FG, activebackground=ACCENT,
                      activeforeground="white", tearoff=0)
        f = tk.Menu(bar, bg=PANEL, fg=FG, activebackground=ACCENT,
                    activeforeground="white", tearoff=0)
        f.add_command(label="Open vault…",             command=self._menu_open)
        f.add_command(label="Restore from backup…",    command=self._restore_backup)
        f.add_command(label="Import plain text…",      command=self._import_plain)
        f.add_command(label="Import 2FA vault…",       command=self._import_c2fa)
        f.add_command(label="Export plain text…",      command=self._export_plain)
        f.add_separator()
        f.add_command(label="Settings…",               command=self._open_settings)
        f.add_command(label="🎲 Password Generator…  Ctrl+G",
                      command=self._open_gen_standalone)
        f.add_separator()
        f.add_command(label="Change master password…", command=self._change_password)
        f.add_command(label="Lock vault  Ctrl+L",      command=self._lock)
        f.add_separator()
        f.add_command(label="Exit",                    command=self._on_close)
        bar.add_cascade(label="File", menu=f)

        self._blur_var = tk.BooleanVar(value=self._settings.blur_secrets)
        self._idle_menu_var = tk.IntVar(value=self._settings.idle_lock_secs)
        self._clip_menu_var = tk.IntVar(value=self._settings.clip_clear_secs)
        opt = tk.Menu(bar, bg=PANEL, fg=FG, activebackground=ACCENT,
                      activeforeground="white", tearoff=0)
        opt.add_command(label="Renew", command=self._renew_password)
        opt.add_separator()
        opt.add_checkbutton(
            label="Blur secrets",
            variable=self._blur_var,
            command=self._on_blur_toggle,
        )
        idle_m = tk.Menu(opt, bg=PANEL, fg=FG, activebackground=ACCENT,
                         activeforeground="white", tearoff=0)
        for secs in IDLE_LOCK_CHOICES:
            idle_m.add_radiobutton(
                label=IDLE_LOCK_LABELS[secs],
                variable=self._idle_menu_var,
                value=secs,
                command=self._on_idle_choice,
            )
        opt.add_cascade(label="Idle lock", menu=idle_m)
        clip_m = tk.Menu(opt, bg=PANEL, fg=FG, activebackground=ACCENT,
                         activeforeground="white", tearoff=0)
        for secs in (15, 30, 60, 120):
            clip_m.add_radiobutton(
                label=f"{secs} seconds",
                variable=self._clip_menu_var,
                value=secs,
                command=self._on_clip_choice,
            )
        opt.add_cascade(label="Clipboard clears", menu=clip_m)
        opt.add_separator()
        opt.add_command(label="All settings…", command=self._open_settings)
        bar.add_cascade(label="Options", menu=opt)

        h = tk.Menu(bar, bg=PANEL, fg=FG, activebackground=ACCENT,
                    activeforeground="white", tearoff=0)
        h.add_command(label="About", command=self._about)
        bar.add_cascade(label="Help", menu=h)
        self.config(menu=bar)
        self.bind_all("<Control-s>", lambda _e: self._autosave())
        self.bind_all("<Control-n>", lambda _e: self._add_item())
        self.bind_all("<Control-f>", lambda _e: self._focus_search())
        self.bind_all("<Control-g>", lambda _e: self._open_gen_standalone())
        self.bind_all("<Control-l>", self._on_lock_shortcut)
        self.bind_all("<Control-c>", self._on_copy_shortcut)
        self.bind_all("<Control-d>", self._on_duplicate_shortcut)
        self.bind_all("<Escape>",    lambda _e: self._on_escape())

    # ── unlock screen ─────────────────────────────────────────────────────

    def _build_unlock_screen(self) -> ttk.Frame:
        f = ttk.Frame(self)
        c = ttk.Frame(f)
        c.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(c, text="🔒  VaultPass", style="Title.TLabel").pack(pady=(0, 4))
        ttk.Label(c, text="Your offline encrypted vault",
                  style="Sub.TLabel").pack(pady=(0, 24))
        ttk.Label(c, text="Master password").pack(anchor="w")
        self._pw_var = tk.StringVar()
        pw_row = ttk.Frame(c)
        pw_row.pack(fill="x", pady=(4, 4))
        pw = ttk.Entry(pw_row, textvariable=self._pw_var, show="•")
        pw.pack(side="left", fill="x", expand=True)
        pw.bind("<Return>", lambda _e: self._try_unlock())
        self._pw_entry_ref = pw
        self._unlock_eye_btn = ttk.Button(
            pw_row, text="Show", style="Small.TButton", width=6,
            command=self._toggle_unlock_pw)
        self._unlock_eye_btn.pack(side="left", padx=(6, 0))
        self._pw_hint = ttk.Label(c, text="", style="Sub.TLabel", foreground=DANGER)
        self._pw_hint.pack(anchor="w", pady=(0, 12))
        ttk.Button(c, text="Unlock", style="Accent.TButton",
                   command=self._try_unlock).pack(anchor="w")
        ttk.Label(c, text="Vault file", style="Sub.TLabel").pack(anchor="w", pady=(18, 2))
        path_row = ttk.Frame(c)
        path_row.pack(fill="x")
        tk.Label(
            path_row, textvariable=self._vault_path_var,
            bg=BG, fg=FG, font=("Segoe UI", 10), anchor="w", justify="left",
            wraplength=340,
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(path_row, text="Open folder", style="Small.TButton",
                   command=self._open_vault_folder).pack(side="left", padx=(8, 0))
        self._home_notice = tk.Frame(c, bg=PANEL)
        self._home_notice_lbl = tk.Label(
            self._home_notice, text="", bg=PANEL, fg=FG,
            font=("Segoe UI", 9), justify="left", anchor="w", wraplength=420,
        )
        self._home_notice_lbl.pack(fill="x", padx=10, pady=(8, 2))
        tk.Button(
            self._home_notice, text="Got it", bg=PANEL, fg=ACCENT,
            relief="flat", font=("Segoe UI", 9),
            activebackground=PANEL, activeforeground=FG,
            cursor="hand2", bd=0, padx=8, pady=4,
            command=self._dismiss_home_notice,
        ).pack(anchor="e", padx=6, pady=(0, 6))
        self._refresh_home_notice()
        return f

    # ── main screen ───────────────────────────────────────────────────────

    def _build_main_screen(self) -> ttk.Frame:
        root = ttk.Frame(self)

        # title row — file actions live in the File menu so this stays one line
        tb = tk.Frame(root, bg=HEADER)
        tb.pack(fill="x")
        tk.Label(tb, text="VaultPass", bg=HEADER, fg=FG,
                 font=("Segoe UI", 13, "bold")).pack(side="left", padx=(14, 0), pady=6)
        self._autofill_btn_var = tk.StringVar(
            value="AutoFill on" if self._autofill_enabled else "AutoFill off")
        tool_kw = dict(
            bg=HEADER, fg=MUTED, relief="flat", font=("Segoe UI", 9),
            activebackground=HEADER, activeforeground=FG,
            cursor="hand2", bd=0, padx=8, pady=4,
        )
        tk.Button(tb, text="Lock", command=self._lock, **tool_kw).pack(
            side="right", padx=(0, 8), pady=4)
        self._autofill_btn = tk.Button(
            tb, textvariable=self._autofill_btn_var,
            command=self._toggle_autofill, **tool_kw)
        self._autofill_btn.pack(side="right", pady=4)
        tk.Button(tb, text="Generator", command=self._open_gen_standalone, **tool_kw).pack(
            side="right", pady=4)
        self._paint_autofill_btn()

        tab_strip = tk.Frame(root, bg=HEADER)
        tab_strip.pack(fill="x", padx=(8, 8))
        self._tab_marks = {}
        for tid, _icon, label in TABS:
            cell = tk.Frame(tab_strip, bg=HEADER)
            cell.pack(side="left", padx=(2, 8))
            btn = tk.Button(
                cell, text=label, bg=HEADER, fg=MUTED,
                relief="flat", font=("Segoe UI", 10),
                activebackground=HEADER, activeforeground=FG,
                cursor="hand2", bd=0, padx=2, pady=4,
                command=lambda t=tid: self._switch_tab(t),
            )
            btn.pack(fill="x")
            mark = tk.Frame(cell, bg=HEADER, height=2)
            mark.pack(fill="x")
            self._tab_btns[tid] = btn
            self._tab_marks[tid] = mark
        tk.Frame(root, bg=BORDER, height=1).pack(fill="x")

        body = ttk.Frame(root)
        body.pack(fill="both", expand=True)

        # ── left panel ────────────────────────────────────────────────────
        left = tk.Frame(body, bg=SIDE, width=324)
        left.pack(side="left", fill="y"); left.pack_propagate(False)

        # search bar
        sh = tk.Frame(left, bg=SIDE)
        sh.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(sh, text="Search", bg=SIDE, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left")
        self._sort_btn = tk.Button(
            sh, text="A→Z", bg=SIDE, fg=MUTED,
            relief="flat", font=("Segoe UI", 8),
            activebackground=SIDE, activeforeground=FG,
            cursor="hand2", bd=0, padx=4,
            command=self._cycle_sort)
        self._sort_btn.pack(side="right")

        se_wrap = tk.Frame(left, bg=INPUT, highlightthickness=1,
                           highlightbackground=BORDER, highlightcolor=ACCENT)
        se_wrap.pack(fill="x", padx=8, pady=(2, 2))
        self._search_var = tk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._filter())
        self._search_entry = tk.Entry(
            se_wrap, textvariable=self._search_var,
            bg=INPUT, fg=FG, insertbackground=FG,
            relief="flat", font=("Segoe UI", 10), bd=0, highlightthickness=0)
        self._search_entry.pack(side="left", fill="x", expand=True, ipady=3, padx=(6, 0))
        self._search_entry.bind("<Down>",   lambda _e: self._search_arrow(+1))
        self._search_entry.bind("<Up>",     lambda _e: self._search_arrow(-1))
        self._search_entry.bind("<Return>", lambda _e: self._search_arrow(0))
        tk.Button(se_wrap, text="✕", bg=INPUT, fg=MUTED,
                  relief="flat", font=("Segoe UI", 9),
                  activebackground=INPUT, activeforeground=DANGER,
                  cursor="hand2", bd=0, padx=6,
                  command=self._clear_search).pack(side="right")

        # syntax hint toggle
        hint_wrap = tk.Frame(left, bg=SIDE)
        hint_wrap.pack(fill="x", padx=8)
        self._hint_visible = False
        self._hint_toggle = tk.Label(
            hint_wrap, text="? syntax", bg=SIDE, fg=MUTED,
            font=("Segoe UI", 7), cursor="hand2")
        self._hint_toggle.pack(anchor="w")
        self._hint_toggle.bind("<Button-1>", lambda _e: self._toggle_hint())
        self._hint_frame = tk.Frame(left, bg=INPUT)
        tk.Label(self._hint_frame,
                 text=('email:gmail   field\n"exact phrase"   quotes\ngit OR lab   either\n'
                       '-term   exclude\npass:*   field set\nuser:me 2fa:yes   AND'),
                 bg=INPUT, fg=MUTED, font=("Courier New", 7),
                 justify="left", anchor="w", padx=8, pady=5).pack(fill="x")

        self._qdesc_var = tk.StringVar(value="")
        tk.Label(left, textvariable=self._qdesc_var, bg=SIDE, fg=ACCENT,
                 font=("Segoe UI", 7), wraplength=250,
                 justify="left", anchor="w").pack(fill="x", padx=10, pady=(0, 2))

        tk.Frame(left, bg=BORDER, height=1).pack(fill="x", padx=10)

        # list container — one Listbox per tab stacked here
        list_container = tk.Frame(left, bg=SIDE)
        list_container.pack(fill="both", expand=True, padx=2)
        for tid, _, _ in TABS:
            frm = tk.Frame(list_container, bg=SIDE)
            lb = _RowList(
                frm,
                on_select=lambda t=tid: self._on_list_select(t),
                on_context=lambda e, t=tid: self._on_list_context(t, e),
                on_open=self._edit_item,
            )
            lb.pack(fill="both", expand=True)
            self._listboxes[tid]   = lb
            self._list_frames[tid] = frm

        # add / delete
        tk.Frame(left, bg=BORDER, height=1).pack(fill="x", padx=10)
        bw = tk.Frame(left, bg=SIDE)
        bw.pack(fill="x", padx=4, pady=(2, 6))
        tk.Button(bw, text="Add", bg=SIDE, fg=ACCENT,
                  relief="flat", font=("Segoe UI", 9),
                  activebackground=SIDE, activeforeground=FG,
                  cursor="hand2", bd=0, padx=8, pady=2,
                  command=self._add_item).pack(side="left")
        tk.Button(bw, text="Delete", bg=SIDE, fg=DANGER,
                  relief="flat", font=("Segoe UI", 9),
                  activebackground=SIDE, activeforeground=FG,
                  cursor="hand2", bd=0, padx=8, pady=2,
                  command=self._delete_item).pack(side="left")

        # ── right panel ───────────────────────────────────────────────────
        right = tk.Frame(body, bg=PANEL)
        right.pack(side="left", fill="both", expand=True)
        tk.Frame(right, bg=BORDER, width=1).pack(side="left", fill="y")

        self._detail_root = tk.Frame(right, bg=PANEL)
        self._detail_root.pack(fill="both", expand=True)
        self._empty_box = tk.Frame(self._detail_root, bg=PANEL)
        self._empty_title = tk.Label(
            self._empty_box, text="", bg=PANEL, fg=FG,
            font=("Segoe UI", 16, "bold"), justify="center")
        self._empty_title.pack(anchor="center")
        self._empty_body = tk.Label(
            self._empty_box, text="", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 10), justify="center", wraplength=380)
        self._empty_body.pack(anchor="center", pady=(6, 14))
        self._empty_action = tk.Button(
            self._empty_box, text="Add", bg=ACCENT, fg="white",
            relief="flat", font=("Segoe UI", 10),
            activebackground=ACTH, activeforeground="white",
            cursor="hand2", bd=0, padx=16, pady=6,
            command=self._add_item)
        self._empty_action.pack(anchor="center")
        self._empty_box.place(relx=0.5, rely=0.42, anchor="center")

        self._detail_canvas = tk.Canvas(self._detail_root, bg=PANEL, highlightthickness=0)
        self._detail_sb = ttk.Scrollbar(self._detail_root, orient="vertical",
                                        command=self._detail_canvas.yview)
        self._detail_canvas.configure(yscrollcommand=self._detail_sb.set)
        self._detail_inner = tk.Frame(self._detail_canvas, bg=PANEL)
        win_id = self._detail_canvas.create_window((0, 0), window=self._detail_inner,
                                                   anchor="nw")
        self._detail_inner.bind("<Configure>", self._sync_detail_scroll)
        self._detail_canvas.bind(
            "<Configure>",
            lambda e: (
                self._detail_canvas.itemconfig(win_id, width=e.width),
                self._sync_detail_scroll(),
            ))
        self._detail_canvas.bind("<MouseWheel>", self._on_scroll)
        self._detail_inner.bind("<MouseWheel>", self._on_scroll)

        # status bar
        self._status_var = tk.StringVar(value="Ready")
        self._clip_var   = tk.StringVar(value="")
        sb_bar = tk.Frame(root, bg=HEADER, height=26)
        sb_bar.pack(fill="x", side="bottom")
        tk.Frame(sb_bar, bg=BORDER, height=1).pack(fill="x")
        tk.Label(sb_bar, textvariable=self._status_var, bg=HEADER, fg=MUTED,
                 font=("Segoe UI", 8), anchor="w").pack(side="left", padx=12, pady=2)
        self._clip_now_btn = tk.Button(
            sb_bar, text="Clear now", bg=HEADER, fg=MUTED,
            relief="flat", font=("Segoe UI", 8),
            activebackground=DANGER, activeforeground="white",
            cursor="hand2", bd=0, padx=8,
            command=lambda: self._cancel_clip_timer(clear=True))
        self._clip_keep_btn = tk.Button(
            sb_bar, text="Keep", bg=HEADER, fg=ACCENT,
            relief="flat", font=("Segoe UI", 8),
            activebackground=ACCENT, activeforeground="white",
            cursor="hand2", bd=0, padx=8,
            command=self._keep_clipboard)
        tk.Label(sb_bar, textvariable=self._clip_var, bg=HEADER, fg=YELLOW,
                 font=("Segoe UI", 8), anchor="e").pack(side="right", padx=(0, 8), pady=2)

        # activate first tab
        self._switch_tab("passwords", initial=True)
        return root

    # ── tab switching ─────────────────────────────────────────────────────

    def _switch_tab(self, tab_id: str, initial: bool = False) -> None:
        if not initial:
            self._list_frames[self._active_tab].pack_forget()
        self._active_tab = tab_id
        self._list_frames[tab_id].pack(fill="both", expand=True)
        for tid, btn in self._tab_btns.items():
            on = tid == tab_id
            btn.config(
                fg=FG if on else MUTED,
                font=("Segoe UI", 10, "bold") if on else ("Segoe UI", 10),
            )
            mark = self._tab_marks.get(tid)
            if mark is not None:
                mark.config(bg=ACCENT if on else HEADER)
        self._clear_detail()
        self._search_var.set("")
        self._filter()

    # ── visibility ────────────────────────────────────────────────────────

    def _show_unlock(self, hint: str = "") -> None:
        if self._main_frame is not None:
            self._main_frame.pack_forget()
        self._unlock_frame.pack(fill="both", expand=True)
        self._pw_var.set("")
        self._unlock_show = False
        self._pw_entry_ref.configure(show="•")
        self._unlock_eye_btn.configure(text="Show")
        self._pw_hint.config(text=hint)
        self._vault_path_var.set(str(self._vault_path))
        self._refresh_home_notice()
        self._pw_entry_ref.focus()

    def _toggle_unlock_pw(self) -> None:
        self._unlock_show = not self._unlock_show
        self._pw_entry_ref.configure(show="" if self._unlock_show else "•")
        self._unlock_eye_btn.configure(text="Hide" if self._unlock_show else "Show")

    def _show_main(self) -> None:
        self._unlock_frame.pack_forget()
        self._main_frame.pack(fill="both", expand=True)
        self._switch_tab("passwords", initial=False)
        self._start_autofill()

    # ── unlock / lock ─────────────────────────────────────────────────────

    def _try_unlock(self) -> None:
        pw = self._pw_var.get()
        if not pw:
            self._pw_hint.config(text="Password cannot be empty."); return
        path = self._vault_path
        if path.exists():
            try:
                data = decrypt_vault(pw, path.read_bytes())
            except Exception:
                self._pw_hint.config(text="Wrong password or damaged vault."); return
            self._master_pw  = pw
            self._preamble   = data.get("preamble", "")
            self._passwords  = [_pw_from(x) for x in data.get("entries", [])]
            self._totp       = [TotpAccount.from_dict(x) for x in data.get("totp", [])]
            self._cards      = [CardEntry.from_dict(x) for x in data.get("cards", [])]
            self._addresses  = [AddressEntry.from_dict(x) for x in data.get("addresses", [])]
            self._logins     = [LoginGroup.from_dict(x) for x in data.get("logins", [])]
            self._images     = [ImageEntry.from_dict(x) for x in data.get("images", [])]
        else:
            self._master_pw = pw
            self._autosave_silent()
        self._settings.last_vault_path = str(self._vault_path)
        self._persist_settings()
        self._show_main()
        self._reset_idle()
        self.after(300, self._maybe_offer_c2fa)

    def _lock(self, reason: str = "", *, save: bool = True) -> None:
        if save and self._master_pw:
            self._autosave_silent()
        self._stop_autofill()
        if self._hud is not None:
            self._hud.destroy()
            self._hud = None
        self._cancel_clip_timer(clear=True)
        self._cancel_idle()
        self._close_extra_windows()
        self._wipe_memory()
        self._show_unlock(hint=reason)

    def _wipe_memory(self) -> None:
        self._master_pw = None
        self._preamble = ""
        self._cancel_totp_tick()
        for lst in (self._passwords, self._totp, self._cards, self._addresses,
                    self._logins, self._images):
            lst.clear()
        self._passwords = []
        self._totp = []
        self._cards = []
        self._addresses = []
        self._logins = []
        self._images = []
        self._filtered = []
        self._sel_idx = -1
        self._shows.clear()
        self._photo_ref = None
        if self._main_frame is None:
            return
        try:
            self._search_var.set("")
        except (tk.TclError, AttributeError):
            pass
        for lb in self._listboxes.values():
            lb.delete(0, tk.END)
        self._clear_detail()

    def _close_extra_windows(self) -> None:
        for w in list(self.winfo_children()):
            if isinstance(w, tk.Toplevel):
                try:
                    w.destroy()
                except tk.TclError:
                    pass

    def _on_activity(self, _event: tk.Event | None = None) -> None:
        if self._master_pw:
            self._reset_idle()

    def _cancel_idle(self) -> None:
        if self._idle_job is not None:
            try:
                self.after_cancel(self._idle_job)
            except tk.TclError:
                pass
            self._idle_job = None

    def _reset_idle(self) -> None:
        self._cancel_idle()
        secs = self._settings.idle_lock_secs
        if not self._master_pw or secs <= 0:
            return
        self._idle_job = self.after(secs * 1000, self._on_idle_timeout)

    def _on_idle_timeout(self) -> None:
        self._idle_job = None
        if self._master_pw:
            mins = max(1, self._settings.idle_lock_secs // 60)
            self._lock(reason=f"Locked after {mins} min idle.")

    def _on_lock_shortcut(self, _event: tk.Event | None = None):
        if self._master_pw:
            self._lock()
        return "break"

    def _focus_is_editable(self) -> bool:
        w = self.focus_get()
        if w is None:
            return False
        return w.winfo_class() in ("Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox")

    def _on_copy_shortcut(self, _event: tk.Event | None = None):
        if not self._master_pw or self._focus_is_editable():
            return
        self._copy_primary()
        return "break"

    def _on_duplicate_shortcut(self, _event: tk.Event | None = None):
        if not self._master_pw or self._focus_is_editable():
            return
        self._duplicate_item()
        return "break"

    # ── search helpers ────────────────────────────────────────────────────

    def _clear_search(self) -> None:
        self._search_var.set("")
        self._search_entry.focus()

    def _focus_search(self) -> None:
        self._search_entry.focus()
        self._search_entry.select_range(0, tk.END)

    def _on_escape(self) -> None:
        if self._search_var.get():
            self._clear_search()
        else:
            self._listboxes[self._active_tab].focus()

    def _search_arrow(self, direction: int) -> None:
        lb = self._listboxes[self._active_tab]
        n  = lb.size()
        if not n:
            return
        sel = lb.curselection()
        cur = sel[0] if sel else -1
        nxt = max(0, min(n - 1, cur + direction))
        lb.selection_clear(0, tk.END)
        lb.selection_set(nxt); lb.see(nxt)
        if self._filtered:
            self._load_detail(self._filtered[nxt])

    def _cycle_sort(self) -> None:
        modes = ("az", "za", "best")
        lbls  = ("A→Z", "Z→A", "★ Best")
        i = (modes.index(self._sort_mode) + 1) % len(modes)
        self._sort_mode = modes[i]
        self._sort_btn.config(text=lbls[i])
        self._filter()

    def _toggle_hint(self) -> None:
        self._hint_visible = not self._hint_visible
        if self._hint_visible:
            self._hint_frame.pack(fill="x", padx=10, pady=(0, 4))
            self._hint_toggle.config(text="▲ syntax")
        else:
            self._hint_frame.pack_forget()
            self._hint_toggle.config(text="? syntax")

    # ── filtering ─────────────────────────────────────────────────────────

    def _filter(self, select_label: str | None = None) -> None:
        q     = self._search_var.get().strip()
        tab   = self._active_tab
        store = self._store()
        lb    = self._listboxes[tab]

        self._qdesc_var.set(describe_query(q) if q else "")

        if tab == "passwords":
            matcher = build_matcher(q)
            matched = [i for i, e in enumerate(store) if matcher(e)]
        else:
            ql = q.lower()
            matched = [i for i, e in enumerate(store)
                       if not ql or ql in _item_haystack(e).lower()]

        # sort
        def _label(i: int) -> str:
            return _item_label(store[i]).lower()

        if self._sort_mode == "az":
            matched.sort(key=_label)
        elif self._sort_mode == "za":
            matched.sort(key=_label, reverse=True)
        elif self._sort_mode == "best" and q and tab == "passwords":
            matched.sort(key=lambda i: score_entry(q, store[i]), reverse=True)
        else:
            matched.sort(key=_label)

        self._filtered = matched
        lb.delete(0, tk.END)
        select_at: int | None = None

        for pos, idx in enumerate(self._filtered):
            item = store[idx]
            lbl = _item_label(item)
            if q and lbl.lower() == q.strip('"').lower():
                fg = GREEN
            elif q and q.strip('"').lower() in lbl.lower():
                fg = ACCENT
            else:
                fg = FG
            lb.insert(tk.END, _item_title(item), _item_subtitle(item), fg)
            if select_label and lbl == select_label:
                select_at = pos

        if select_at is not None:
            lb.selection_set(select_at); lb.see(select_at)
            self._load_detail(self._filtered[select_at])
        elif self._filtered:
            lb.selection_set(0)
            self._load_detail(self._filtered[0])
        else:
            self._clear_detail(searching=bool(q))

        icons = {"passwords":"🔑","totp":"⏱","cards":"💳","addresses":"🏠",
                 "logins":"🔗","images":"🖼"}
        self._set_status(
            f"{icons[tab]} {len(store)} total  •  {len(self._filtered)} shown"
            + (f"  •  query: {q}" if q else "")
        )

    def _on_list_select(self, tab_id: str, _evt: object = None) -> None:
        if tab_id != self._active_tab:
            return
        sel = self._listboxes[tab_id].curselection()
        if not sel or not self._filtered:
            return
        idx = self._filtered[sel[0]]
        self._load_detail(idx)

    # ── detail panel ─────────────────────────────────────────────────────

    def _clear_detail(self, searching: bool = False) -> None:
        self._cancel_totp_tick()
        for w in self._detail_inner.winfo_children():
            w.destroy()
        self._detail_canvas.pack_forget()
        self._detail_sb.pack_forget()
        if searching:
            title, body = "No matches", "Nothing in this tab fits that search."
            self._empty_action.config(
                text="Clear search", command=self._clear_search,
                bg=PANEL, fg=ACCENT, activebackground=PANEL, activeforeground=FG)
        else:
            title, body = _TAB_EMPTY.get(
                self._active_tab, ("Empty", "Nothing here yet."))
            self._empty_action.config(
                text="Add", command=self._add_item,
                bg=ACCENT, fg="white", activebackground=ACTH, activeforeground="white")
        self._empty_title.config(text=title)
        self._empty_body.config(text=body)
        self._empty_box.place(relx=0.5, rely=0.42, anchor="center")
        self._sel_idx = -1

    def _open_detail_canvas(self) -> tk.Frame:
        self._empty_box.place_forget()
        self._detail_sb.pack(side="right", fill="y")
        self._detail_canvas.pack(side="left", fill="both", expand=True)
        for w in self._detail_inner.winfo_children():
            w.destroy()
        self._shows = {}
        pad = tk.Frame(self._detail_inner, bg=PANEL)
        pad.pack(fill="both", expand=True, padx=12, pady=10)
        return pad

    def _load_detail(self, idx: int) -> None:
        self._cancel_totp_tick()
        self._sel_idx = idx
        tab   = self._active_tab
        store = self._store()
        if idx < 0 or idx >= len(store):
            self._clear_detail(); return
        item = store[idx]
        pad  = self._open_detail_canvas()
        {
            "passwords": self._detail_password,
            "totp":      self._detail_totp,
            "cards":     self._detail_card,
            "addresses": self._detail_address,
            "logins":    self._detail_login,
            "images":    self._detail_image,
        }[tab](pad, item)

    def _top_bar(self, pad: tk.Frame, title: str, badge: str = "",
                 badge_color: str = ACCENT) -> None:
        top = tk.Frame(pad, bg=PANEL)
        top.pack(fill="x", pady=(0, 4))
        tk.Label(top, text=title, bg=PANEL, fg=FG,
                 font=("Segoe UI", 15, "bold"),
                 wraplength=480, justify="left").pack(side="left", anchor="w")
        if badge:
            tk.Label(top, text=badge, bg=PANEL, fg=badge_color,
                     font=("Segoe UI", 9)).pack(side="left", padx=(10, 0), anchor="s")
        _detail_btn(top, "Delete", self._delete_item, bg=DANGER).pack(
            side="right")
        _detail_btn(top, "Edit", self._edit_item).pack(
            side="right", padx=(0, 2))
        _detail_btn(top, "Duplicate", self._duplicate_item).pack(
            side="right", padx=(0, 2))
        tk.Frame(pad, bg=BORDER, height=1).pack(fill="x", pady=(4, 12))

    def _detail_password(self, pad: tk.Frame, ent: SiteEntry) -> None:
        self._top_bar(pad, ent.domain)
        last_section: str | None = None
        for key, val in ent.lines:
            sec = key.split(" — ")[0] if " — " in key else None
            disp = key.split(" — ")[1] if " — " in key else key
            if (val or "").strip() in _NULL_VALS:
                continue
            if sec and sec != last_section:
                sf = tk.Frame(pad, bg=PANEL)
                sf.pack(fill="x", pady=(8, 4))
                tk.Label(sf, text=sec, bg=PANEL, fg=MUTED,
                         font=("Segoe UI", 8, "bold")).pack(side="left")
                tk.Frame(sf, bg=BORDER, height=1).pack(
                    side="left", fill="x", expand=True, padx=(8, 0), pady=4)
                last_section = sec
            if _is_multiline(key):
                val = normalize_code_lines(val) or val
            click = None
            if disp == "2FA (Two-Factor)" and _field_says_yes(val):
                account = matching_totp(ent.domain, self._totp)
                if account is not None:
                    def click(_account=account) -> None:
                        try:
                            self._copy(current_code(_account))
                        except ValueError as ex:
                            self._set_status(str(ex))
            _field_row(pad, disp, val, self._copy,
                       secret=_is_sensitive(key),
                       shows_dict=self._shows,
                       start_hidden=self._settings.blur_secrets,
                       on_click=click)

    def _cancel_totp_tick(self) -> None:
        job = getattr(self, "_totp_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
            self._totp_job = None

    def _detail_totp(self, pad: tk.Frame, account: TotpAccount) -> None:
        self._top_bar(pad, account.display_name())
        shown = {"on": True}
        code_lbl = tk.Label(
            pad, text="", bg=PANEL, fg=FG,
            font=("Consolas", 32), anchor="w", cursor="hand2")
        code_lbl.pack(anchor="w", pady=(4, 0))
        meta = tk.Frame(pad, bg=PANEL)
        meta.pack(fill="x", pady=(2, 6))
        left_lbl = tk.Label(meta, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        left_lbl.pack(side="left")
        reveal_btn = tk.Button(
            meta, text="Hide", bg=PANEL, fg=MUTED, relief="flat",
            font=("Segoe UI", 9), activebackground=PANEL, activeforeground=FG,
            cursor="hand2", bd=0, padx=8)
        reveal_btn.pack(side="left")

        track = tk.Frame(pad, bg=BORDER, height=3)
        track.pack(fill="x", pady=(0, 14))
        track.pack_propagate(False)
        fill = tk.Frame(track, bg=ACCENT, height=3)
        fill.place(relx=0, rely=0, relheight=1, relwidth=1)

        def _pretty(code: str) -> str:
            if len(code) <= 4:
                return code
            mid = len(code) // 2
            return f"{code[:mid]} {code[mid:]}"

        def _paint() -> None:
            if not code_lbl.winfo_exists():
                return
            try:
                code = current_code(account)
                left = seconds_remaining(account.period_seconds)
            except ValueError:
                code_lbl.config(text="—")
                left_lbl.config(text="")
                return
            if shown["on"]:
                code_lbl.config(text=_pretty(code), fg=FG)
            else:
                code_lbl.config(text=_pretty("·" * account.digits), fg=MUTED)
            left_lbl.config(
                text=f"{left}s left",
                fg=DANGER if left <= 5 else MUTED,
            )
            frac = left / max(1, account.period_seconds)
            fill.place(relx=0, rely=0, relheight=1, relwidth=frac)
            fill.config(bg=DANGER if left <= 5 else ACCENT)

        def _tick() -> None:
            _paint()
            if code_lbl.winfo_exists():
                self._totp_job = self.after(1000, _tick)

        def _reveal() -> None:
            shown["on"] = not shown["on"]
            reveal_btn.config(text="Hide" if shown["on"] else "Show")
            _paint()

        def _copy_code() -> None:
            try:
                self._copy(current_code(account))
            except ValueError as ex:
                self._set_status(str(ex))

        code_lbl.bind("<Button-1>", lambda _e: _copy_code())
        reveal_btn.config(command=_reveal)
        tk.Button(
            meta, text="Copy", bg=PANEL, fg=ACCENT, relief="flat",
            font=("Segoe UI", 9), activebackground=PANEL, activeforeground=FG,
            cursor="hand2", bd=0, padx=8, command=_copy_code,
        ).pack(side="left")

        _tick()
        rows: list[tuple[str, str]] = []
        if account.issuer and account.label and account.issuer.strip().lower() != account.label.strip().lower():
            rows.append(("Account", account.label))
        if account.category:
            rows.append(("Category", account.category))
        if account.algorithm != "SHA1" or account.period_seconds != 30 or account.digits != 6:
            rows.append(("Algorithm", account.algorithm))
            rows.append(("Period", f"{account.period_seconds}s"))
            rows.append(("Digits", str(account.digits)))
        for label, val in rows:
            _field_row(pad, label, val, self._copy)

    def _detail_card(self, pad: tk.Frame, c: CardEntry) -> None:
        badge_colors = {"Debit": "#4a90e2", "Credit": "#e24a4a",
                        "Prepaid": "#4ae296", "Gift": YELLOW}
        self._top_bar(pad, c.name, c.card_type,
                      badge_colors.get(c.card_type, ACCENT))
        # masked number preview
        mn = tk.Frame(pad, bg=INPUT)
        mn.pack(fill="x", pady=(0, 12))
        self._masked_lbl = tk.Label(mn, text=c.masked_number(),
                                    bg=INPUT, fg=FG,
                                    font=("Courier New", 14, "bold"), padx=12, pady=8)
        self._masked_lbl.pack(side="left")
        self._masked_lbl.configure(cursor="hand2")
        self._masked_lbl.bind("<Button-1>", lambda _e, n=c.number: self._copy(n))
        # show-full toggle
        _full = {"on": False, "num": c.display_number(), "masked": c.masked_number()}
        def _toggle_num() -> None:
            _full["on"] = not _full["on"]
            self._masked_lbl.config(
                text=_full["num"] if _full["on"] else _full["masked"])
        tk.Button(mn, text="👁", bg=INPUT, fg=MUTED,
                  relief="flat", font=("Segoe UI", 11),
                  activebackground=INPUT, activeforeground=FG,
                  cursor="hand2", bd=0, padx=8,
                  command=_toggle_num).pack(side="left")
        _copy_btn(mn, c.number, self._copy).pack(side="right", padx=8, pady=6)

        for label, val, secret in [
            ("Expiry",  c.expiry, False),
            ("CVV",     c.cvv,    True),
            ("PIN",     c.pin,    True),
            ("Bank",    c.bank,   False),
            ("Notes",   c.notes,  False),
        ]:
            if val:
                _field_row(pad, label, val, self._copy,
                           secret=secret,
                           shows_dict=self._shows,
                           start_hidden=self._settings.blur_secrets)

    def _detail_address(self, pad: tk.Frame, a: AddressEntry) -> None:
        self._top_bar(pad, a.label)
        # formatted block
        block = a.full_address()
        addr_frame = tk.Frame(pad, bg=INPUT)
        addr_frame.pack(fill="x", pady=(0, 12))
        addr_lbl = tk.Label(addr_frame, text=block, bg=INPUT, fg=FG,
                            font=("Segoe UI", 11), justify="left",
                            padx=12, pady=8, cursor="hand2")
        addr_lbl.pack(side="left")
        addr_lbl.bind("<Button-1>", lambda _e, b=block: self._copy(b))
        _copy_btn(addr_frame, block, self._copy).pack(
            side="right", padx=8, pady=8, anchor="n")
        for label, val in [
            ("Street",  a.line1),
            ("Apt/Unit",a.line2),
            ("City",    a.city),
            ("State",   a.state),
            ("ZIP",     a.zipcode),
            ("Country", a.country),
            ("Notes",   a.notes),
        ]:
            if val:
                _field_row(pad, label, val, self._copy)

    def _detail_login(self, pad: tk.Frame, g: LoginGroup) -> None:
        self._top_bar(pad, f"Login via {g.via}")
        if g.email:
            _field_row(pad, "Account email", g.email, self._copy)
        if g.notes:
            _field_row(pad, "Notes", g.notes, self._copy)
        tk.Label(pad, text=f"Sites using this login  ({len(g.sites)})",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(12, 4))
        for site in g.sites:
            row = tk.Frame(pad, bg=PANEL)
            row.pack(fill="x", pady=2)
            tk.Label(row, text="•", bg=PANEL, fg=ACCENT,
                     font=("Segoe UI", 11)).pack(side="left", padx=(0, 8))
            site_lbl = tk.Label(row, text=site, bg=PANEL, fg=FG,
                                font=("Segoe UI", 10), anchor="w", cursor="hand2")
            site_lbl.pack(side="left", fill="x", expand=True)
            site_lbl.bind("<Button-1>", lambda _e, s=site: self._copy(s))

    def _detail_image(self, pad: tk.Frame, img: ImageEntry) -> None:
        cat_colors = {"ID": "#4a90e2", "Card": "#e24a4a",
                      "License": "#9ce24a", "Passport": "#4ae2c8",
                      "Insurance": YELLOW}
        self._top_bar(pad, img.name, img.category,
                      cat_colors.get(img.category, ACCENT))
        # image display
        if img.data_b64:
            try:
                raw = base64.b64decode(img.data_b64)
                if PIL_OK:
                    pil_img = Image.open(io.BytesIO(raw))
                    pil_img.thumbnail((520, 340))
                    self._photo_ref = ImageTk.PhotoImage(pil_img)
                else:
                    self._photo_ref = tk.PhotoImage(data=img.data_b64)
                img_lbl = tk.Label(pad, image=self._photo_ref,
                                   bg=PANEL, cursor="hand2")
                img_lbl.pack(anchor="w", pady=(0, 12))
            except Exception as ex:
                tk.Label(pad, text=f"(cannot display image: {ex})",
                         bg=PANEL, fg=MUTED).pack(anchor="w")
        # save-out button
        def _save_image() -> None:
            ext = {"image/jpeg": ".jpg", "image/gif": ".gif",
                   "image/bmp": ".bmp"}.get(img.mime, ".png")
            p = filedialog.asksaveasfilename(
                title="Save image",
                defaultextension=ext,
                initialfile=img.name + ext,
                filetypes=[("Image", f"*{ext}"), ("All", "*.*")],
            )
            if p:
                Path(p).write_bytes(base64.b64decode(img.data_b64))
                messagebox.showinfo("VaultPass", f"Saved to {p}")
        row = tk.Frame(pad, bg=PANEL); row.pack(fill="x", pady=(0, 8))
        tk.Button(row, text="💾 Save image to file…",
                  bg=INPUT, fg=FG, relief="flat", font=("Segoe UI", 9),
                  activebackground=ACCENT, activeforeground="white",
                  cursor="hand2", bd=0, padx=10, pady=4,
                  command=_save_image).pack(side="left")
        tk.Label(row, text=f"  {img.size_kb()} KB  •  {img.mime}",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        if img.notes:
            _field_row(pad, "Notes", img.notes, self._copy)

    def _sync_detail_scroll(self, _e: tk.Event | None = None) -> None:
        canvas = self._detail_canvas
        bbox = canvas.bbox("all")
        canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
        if not bbox or not canvas.winfo_ismapped():
            return
        content_h = bbox[3] - bbox[1]
        if content_h <= canvas.winfo_height() + 2:
            if self._detail_sb.winfo_ismapped():
                self._detail_sb.pack_forget()
        elif not self._detail_sb.winfo_ismapped():
            self._detail_sb.pack(side="right", fill="y")

    def _on_scroll(self, e: tk.Event) -> str:
        steps = _wheel_steps(int(getattr(e, "delta", 0) or 0))
        if steps:
            self._detail_canvas.yview_scroll(steps, "units")
        return "break"

    def _on_global_wheel(self, event: tk.Event) -> str | None:
        self._on_activity(event)
        try:
            widget = self.winfo_containing(*self.winfo_pointerxy())
        except tk.TclError:
            widget = event.widget
        target = _scroll_target(widget)
        if target is None:
            return None
        steps = _wheel_steps(int(getattr(event, "delta", 0) or 0))
        if not steps:
            return None
        try:
            target.yview_scroll(steps, "units")
        except tk.TclError:
            return None
        return "break"

    # ── CRUD ──────────────────────────────────────────────────────────────

    def _add_item(self) -> None:
        if not self._master_pw: return
        dlg_cls = {
            "passwords": EntryDialog,
            "totp":      TotpDialog,
            "cards":     CardDialog,
            "addresses": AddressDialog,
            "logins":    LoginGroupDialog,
            "images":    ImageDialog,
        }[self._active_tab]
        dlg = dlg_cls(self)
        self.wait_window(dlg)
        if dlg.result:
            self._store().append(dlg.result)
            self._autosave_silent()
            self._filter(select_label=_item_label(dlg.result))
            self._set_status(f"Added '{_item_label(dlg.result)}'")

    def _edit_item(self) -> None:
        idx = self._sel_idx
        if idx < 0: return
        store = self._store()
        existing = store[idx]
        dlg_cls = {
            "passwords": EntryDialog,
            "totp":      TotpDialog,
            "cards":     CardDialog,
            "addresses": AddressDialog,
            "logins":    LoginGroupDialog,
            "images":    ImageDialog,
        }[self._active_tab]
        dlg = dlg_cls(self, existing=existing)
        self.wait_window(dlg)
        if dlg.result:
            store[idx] = dlg.result
            self._autosave_silent()
            self._filter(select_label=_item_label(dlg.result))

    def _delete_item(self) -> None:
        idx = self._sel_idx
        if idx < 0: return
        store = self._store()
        lbl = _item_label(store[idx])
        if not messagebox.askyesno("Delete", f"Delete '{lbl}'?", parent=self): return
        store.pop(idx)
        self._sel_idx = -1
        self._autosave_silent()
        self._clear_detail()
        self._filter()
        self._set_status(f"Deleted '{lbl}'")

    def _duplicate_item(self) -> None:
        idx = self._sel_idx
        if idx < 0 or not self._master_pw:
            return
        original = self._store()[idx]
        clone = _clone_item(original)
        self._store().append(clone)
        self._autosave_silent()
        self._filter(select_label=_item_label(clone))
        self._set_status(f"Duplicated '{_item_label(original)}'")
        self._edit_item()

    def _on_list_context(self, tab_id: str, event: tk.Event) -> None:
        if not self._master_pw or tab_id != self._active_tab:
            return
        lb = self._listboxes[tab_id]
        idx = lb.index_at(event)
        if idx < 0 or idx >= lb.size():
            return
        lb.selection_clear(0, tk.END)
        lb.selection_set(idx)
        lb.activate(idx)
        self._on_list_select(tab_id)
        item = self._store()[self._filtered[idx]] if self._filtered else None
        if item is None:
            return

        menu = tk.Menu(self, tearoff=0, bg=PANEL, fg=FG,
                       activebackground=ACCENT, activeforeground="white")
        copies = _copy_actions(item)
        for label, val in copies:
            if val:
                menu.add_command(label=label, command=lambda v=val: self._copy(v))
        if copies:
            menu.add_separator()
        menu.add_command(label="Edit", command=self._edit_item)
        menu.add_command(label="Duplicate  Ctrl+D", command=self._duplicate_item)
        menu.add_separator()
        menu.add_command(label="Delete", command=self._delete_item)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _copy_primary(self) -> None:
        idx = self._sel_idx
        if idx < 0:
            return
        item = self._store()[idx]
        for _, val in _copy_actions(item):
            if val:
                self._copy(val)
                return
        self._set_status("Nothing to copy.")

    # ── clipboard ─────────────────────────────────────────────────────────

    def _copy(self, val: str) -> None:
        if not val:
            return
        self._cancel_clip_timer(clear=False)
        self.clipboard_clear()
        self.clipboard_append(val)
        self.update()
        self._set_status("Copied")
        self._clip_left = self._settings.clip_clear_secs
        self._show_clip_buttons(True)
        self._clip_tick()
        self._reset_idle()

    def _clip_tick(self) -> None:
        n = self._clip_left
        if n <= 0:
            self._cancel_clip_timer(clear=True)
            return
        self._clip_var.set(f"Clipboard clears in {n}s")
        self._clip_left = n - 1
        self._clip_job = self.after(1000, self._clip_tick)

    def _show_clip_buttons(self, show: bool) -> None:
        if show:
            self._clip_keep_btn.pack(side="right", padx=(0, 2), pady=2)
            self._clip_now_btn.pack(side="right", padx=(0, 6), pady=2)
        else:
            self._clip_keep_btn.pack_forget()
            self._clip_now_btn.pack_forget()

    def _keep_clipboard(self) -> None:
        self._cancel_clip_timer(clear=False)
        self._clip_var.set("Clipboard kept until next copy or lock.")
        self._show_clip_buttons(False)

    def _cancel_clip_timer(self, *, clear: bool, notice: bool = True) -> None:
        if self._clip_job is not None:
            try:
                self.after_cancel(self._clip_job)
            except tk.TclError:
                pass
            self._clip_job = None
        self._clip_left = 0
        self._show_clip_buttons(False)
        if clear:
            try:
                self.clipboard_clear()
            except tk.TclError:
                pass
            if notice:
                self._clip_var.set("Clipboard cleared.")
                self.after(
                    4000,
                    lambda: self._clip_var.set("")
                    if self._clip_var.get() == "Clipboard cleared." else None,
                )
            else:
                self._clip_var.set("")
        elif not self._clip_var.get().startswith("Clipboard kept"):
            self._clip_var.set("")

    # ── save / load ───────────────────────────────────────────────────────

    def _vault_dict(self) -> dict[str, Any]:
        return {
            "version":   3,
            "preamble":  self._preamble,
            "entries":   [_pw_to(e)               for e in self._passwords],
            "totp":      [a.to_dict()             for a in self._totp],
            "cards":     [c.to_dict()              for c in self._cards],
            "addresses": [a.to_dict()              for a in self._addresses],
            "logins":    [g.to_dict()              for g in self._logins],
            "images":    [i.to_dict()              for i in self._images],
        }

    def _autosave_silent(self) -> None:
        if not self._master_pw: return
        blob = encrypt_vault(self._master_pw, self._vault_dict())
        save_vault_blob(self._vault_path, blob)

    def _autosave(self) -> None:
        if not self._master_pw: return
        self._autosave_silent()
        self._set_status("Saved.")

    # ── file actions ─────────────────────────────────────────────────────

    def _menu_open(self) -> None:
        p = filedialog.askopenfilename(
            title="Open vault",
            filetypes=[("VaultPass", "*.vpm"), ("All", "*.*")])
        if not p:
            return
        if self._master_pw:
            self._lock()
        self._vault_path = Path(p)
        self._vault_path_var.set(str(self._vault_path))
        self._show_unlock()

    def _restore_backup(self) -> None:
        bak = vault_backup_path(self._vault_path)
        if not bak.is_file():
            messagebox.showinfo(
                "Restore backup",
                f"No backup found for this vault:\n{bak}",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Restore backup",
            "Replace the current vault file with the previous save (.bak)?\n\n"
            "The vault will lock. In-memory edits are discarded (the current file is not saved first).\n"
            "If you changed the master password since that save, unlock with the old password.\n\n"
            f"Backup:\n{bak}",
            parent=self,
            icon="warning",
        ):
            return
        try:
            restore_vault_from_backup(self._vault_path)
        except OSError as ex:
            messagebox.showerror("Restore failed", str(ex), parent=self)
            return
        self._lock(reason="Backup restored. Unlock to continue.", save=False)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self, self._settings)
        self.wait_window(dlg)
        if not dlg.result:
            return
        dlg.result.last_vault_path = str(self._vault_path)
        self._settings = dlg.result
        self._persist_settings()
        self._apply_settings()
        self._set_status("Settings saved.")

    def _apply_settings(self) -> None:
        if self._hud is not None:
            self._hud.set_hide_ms(self._settings.hud_hide_secs * 1000)
        want_af = self._settings.autofill_enabled
        if self._master_pw and want_af != self._autofill_enabled:
            self._autofill_enabled = want_af
            if want_af:
                self._start_autofill()
            else:
                self._stop_autofill()
        elif not self._master_pw:
            self._autofill_enabled = want_af
        self._paint_autofill_btn()
        self._sync_option_vars()
        if self._master_pw and self._sel_idx >= 0 and getattr(self, "_detail_inner", None) is not None:
            self._load_detail(self._sel_idx)
        self._reset_idle()

    def _persist_settings(self) -> None:
        self._settings.last_vault_path = str(self._vault_path)
        self._settings.autofill_enabled = self._autofill_enabled
        try:
            save_settings(self._settings)
        except OSError:
            pass

    def _ask_passphrase(self, title: str, prompt: str) -> str | None:
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.configure(bg=BG)
        dlg.geometry("420x180")
        dlg.transient(self)
        dlg.grab_set()
        var = tk.StringVar()
        chosen: dict[str, str | None] = {"v": None}
        tk.Label(dlg, text=prompt, bg=BG, fg=FG, font=("Segoe UI", 10),
                 wraplength=380, justify="left").pack(anchor="w", padx=16, pady=(16, 8))
        entry = ttk.Entry(dlg, textvariable=var, show="•")
        entry.pack(fill="x", padx=16)
        entry.focus()

        def _ok() -> None:
            chosen["v"] = var.get()
            dlg.destroy()

        entry.bind("<Return>", lambda _e: _ok())
        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=16, pady=16)
        ttk.Button(bar, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(bar, text="Import", style="Accent.TButton", command=_ok).pack(side="right")
        self.wait_window(dlg)
        return chosen["v"]

    def _merge_c2fa_accounts(self, accounts: list[TotpAccount], source: str) -> int:
        added = merge_accounts(self._totp, accounts)
        if added:
            self._autosave_silent()
        self._set_status(
            f"Imported {added} 2FA account(s) from {source}"
            + ("  •  already in the vault" if added == 0 else "")
        )
        if added:
            self._switch_tab("totp")
        return added

    def _read_c2fa(self, path: Path, passphrase: str) -> list[TotpAccount] | None:
        try:
            return decrypt_c2fa(path.read_bytes(), passphrase)
        except ValueError as ex:
            messagebox.showerror("Import 2FA", str(ex), parent=self)
            return None
        except OSError as ex:
            messagebox.showerror("Import 2FA", str(ex), parent=self)
            return None

    def _import_c2fa(self) -> None:
        if not self._master_pw:
            return
        p = filedialog.askopenfilename(
            title="Import 2FA vault",
            filetypes=[("custom2fa", "*.c2fa"), ("All", "*.*")])
        if not p:
            return
        path = Path(p)
        passphrase = self._ask_passphrase(
            "2FA password",
            "Password for this 2FA file.\n"
            "If it is the same as this vault, enter that password.",
        )
        if passphrase is None:
            return
        accounts = self._read_c2fa(path, passphrase)
        if accounts is None:
            return
        self._merge_c2fa_accounts(accounts, path.name)

    def _maybe_offer_c2fa(self) -> None:
        if not self._master_pw or self._settings.totp_import_offered:
            return
        paths = c2fa_candidates()
        if not paths:
            return
        path = paths[0]
        if not messagebox.askyesno(
            "Import 2FA",
            f"Found an existing authenticator file:\n{path}\n\n"
            "Import those accounts into this vault?\n"
            "The original file stays where it is.",
            parent=self,
        ):
            self._settings.totp_import_offered = True
            self._persist_settings()
            return
        try:
            accounts = decrypt_c2fa(path.read_bytes(), self._master_pw)
        except ValueError:
            other = self._ask_passphrase(
                "2FA password",
                "That file uses a different password.\nEnter the old 2FA password:",
            )
            if not other:
                self._settings.totp_import_offered = True
                self._persist_settings()
                return
            accounts = self._read_c2fa(path, other)
            if accounts is None:
                return
        except OSError as ex:
            messagebox.showerror("Import 2FA", str(ex), parent=self)
            return
        self._settings.totp_import_offered = True
        self._persist_settings()
        self._merge_c2fa_accounts(accounts, path.name)

    def _import_plain(self) -> None:
        if not self._master_pw: return
        p = filedialog.askopenfilename(
            title="Import plain text",
            filetypes=[("Text", "*.txt"), ("All", "*.*")])
        if not p: return
        try:
            text = Path(p).read_text(encoding="utf-8")
            preamble, pw_entries = parse_vault_text(text)
            pw_entries = [_normalize_site(e) for e in pw_entries]
            cards, addrs, logins, remaining = parse_preamble(preamble)

            replace = messagebox.askyesno(
                "Import",
                f"Found:\n"
                f"  • {len(pw_entries)} password entries\n"
                f"  • {len(cards)} cards\n"
                f"  • {len(addrs)} addresses\n"
                f"  • {len(logins)} login groups\n\n"
                "Replace all existing data?  (No = merge)",
            )
            if replace:
                self._preamble   = remaining
                self._passwords  = pw_entries
                self._cards      = cards
                self._addresses  = addrs
                self._logins     = logins
            else:
                existing_pw_domains = {e.domain for e in self._passwords}
                self._passwords += [e for e in pw_entries
                                    if e.domain not in existing_pw_domains]
                existing_card_names = {c.name for c in self._cards}
                self._cards    += [c for c in cards if c.name not in existing_card_names]
                existing_addr   = {a.label for a in self._addresses}
                for a in addrs:
                    if a.label in existing_addr:
                        a.label = a.label + " (imported)"
                self._addresses += addrs
                self._logins    += logins

            self._autosave_silent()
            self._switch_tab("passwords", initial=False)
            messagebox.showinfo("Import", "Done! All data imported and saved.")
        except Exception as ex:
            messagebox.showerror("Import failed", str(ex))

    def _confirm_password(self, prompt: str = "Re-enter master password to continue:") -> bool:
        """Show a modal password-confirmation dialog. Returns True only on correct match."""
        dlg = tk.Toplevel(self)
        dlg.configure(bg=BG)
        dlg.title("Confirm identity")
        dlg.geometry("360x180")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self)
        confirmed = tk.BooleanVar(value=False)

        ttk.Frame(dlg, height=10).pack()
        ttk.Label(dlg, text=prompt, style="Sub.TLabel",
                  wraplength=320).pack(padx=20, anchor="w")
        pw_var = tk.StringVar()
        err_var = tk.StringVar()

        pw_e = ttk.Entry(dlg, textvariable=pw_var, show="•", width=34)
        pw_e.pack(padx=20, pady=(6, 2), fill="x")

        tk.Label(dlg, textvariable=err_var, bg=BG, fg=DANGER,
                 font=("Segoe UI", 8)).pack(anchor="w", padx=20)

        def _ok() -> None:
            if pw_var.get() == self._master_pw:
                confirmed.set(True)
                dlg.destroy()
            else:
                err_var.set("Incorrect password.")
                pw_var.set("")
                pw_e.focus()

        pw_e.bind("<Return>", lambda _e: _ok())
        bar = ttk.Frame(dlg); bar.pack(fill="x", padx=20, pady=(8, 0))
        ttk.Button(bar, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(bar, text="Confirm", style="Accent.TButton",
                   command=_ok).pack(side="right")
        pw_e.focus()
        self.wait_window(dlg)
        return confirmed.get()

    def _export_plain(self) -> None:
        if not self._master_pw:
            return

        # ── step 1: re-enter master password ──────────────────────────────
        if not self._confirm_password(
            "Exporting creates an unencrypted file.\n"
            "Re-enter your master password to authorise:"
        ):
            self._set_status("Export cancelled.")
            return

        # ── step 2: choose whether sensitive fields are hidden ─────────────
        hide_sensitive = messagebox.askyesno(
            "Export mode",
            "Hide sensitive fields in the exported file?\n\n"
            "Yes  →  Passwords, phrases, recovery codes replaced with [HIDDEN]\n"
            "No   →  Export everything in plain text  ⚠ store securely",
            icon="warning",
        )

        # ── step 3: pick save path ─────────────────────────────────────────
        p = filedialog.asksaveasfilename(
            title="Export plain text",
            defaultextension=".txt",
            filetypes=[("Text", "*.txt")],
        )
        if not p:
            return

        # ── step 4: build output, optionally masking sensitive values ──────
        try:
            if hide_sensitive:
                from vault_format import SiteEntry as _SE
                masked: list[_SE] = []
                for ent in self._passwords:
                    lines = [
                        (k, "[HIDDEN]" if _is_sensitive(k) else v)
                        for k, v in ent.lines
                    ]
                    masked.append(_SE(domain=ent.domain, lines=lines))
                out = serialize_vault_text(self._preamble, masked)
                suffix = "  •  Sensitive fields are replaced with [HIDDEN]."
            else:
                out = serialize_vault_text(self._preamble, self._passwords)
                suffix = "  •  All fields exported in plain text."

            Path(p).write_text(out, encoding="utf-8")
            messagebox.showwarning(
                "Export complete",
                f"Saved to:\n{p}\n\n"
                "⚠  This file is NOT encrypted.\n"
                "Delete or secure it after use.\n"
                f"{suffix}\n\n"
                "Cards, addresses, images, and 2FA accounts are never exported."
            )
            self._set_status(f"Exported to {p}")
        except OSError as ex:
            messagebox.showerror("Export failed", str(ex))

    def _change_password(self) -> None:
        if not self._master_pw: return
        dlg = ChangePwDialog(self, self._master_pw)
        self.wait_window(dlg)
        if dlg.result:
            self._master_pw = dlg.result
            self._autosave_silent()
            self._set_status("Master password changed.")

    # ── misc ──────────────────────────────────────────────────────────────

    def _open_gen_standalone(self) -> None:
        """Open the password generator as a standalone tool (no callback)."""
        PasswordGenDialog(self)

    def _set_status(self, msg: str) -> None:
        self._status_var.set(msg)

    def _open_vault_folder(self) -> None:
        folder = Path(self._vault_path).parent
        if not folder.is_dir():
            self._pw_hint.config(text="That folder is not there yet.")
            return
        try:
            if os.name == "nt":
                os.startfile(folder)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as ex:
            self._pw_hint.config(text=str(ex))

    def _refresh_home_notice(self) -> None:
        place = None if self._settings.home_notice_seen else casual_place(app_dir())
        if not place:
            self._home_notice.pack_forget()
            return
        self._home_notice_lbl.config(
            text=(
                f"VaultPass is in {place}. The vault file is stored next to the exe. "
                "Move VaultPass.exe and !vault.vpm together if you put them somewhere else."
            )
        )
        if not self._home_notice.winfo_ismapped():
            self._home_notice.pack(fill="x", pady=(12, 0))

    def _dismiss_home_notice(self) -> None:
        self._settings.home_notice_seen = True
        self._persist_settings()
        self._home_notice.pack_forget()

    def _about(self) -> None:
        clip = self._settings.clip_clear_secs
        idle = IDLE_LOCK_LABELS.get(self._settings.idle_lock_secs, "Off")
        dlg = tk.Toplevel(self)
        dlg.title("About VaultPass")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        body = tk.Frame(dlg, bg=BG)
        body.pack(fill="both", padx=22, pady=18)
        tk.Label(body, text="VaultPass", bg=BG, fg=FG,
                 font=("Segoe UI", 16, "bold")).pack(anchor="w")
        tk.Label(body, text="Offline encrypted vault", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(0, 12))
        lines = [
            "Passwords, 2FA, cards, addresses, login via, and images.",
            "PBKDF2-HMAC-SHA256, 480,000 iterations, then AES-Fernet.",
            f"Clipboard clears after {clip}s. Idle lock: {idle}.",
            "Ctrl+N add      Ctrl+F search      Ctrl+S save",
            "Ctrl+C copy     Ctrl+D duplicate   Ctrl+L lock",
            "Click hidden dots to show a password. Click it again to copy.",
            "Options → Renew replaces the open password and saves it.",
            "Right-click a row to copy, edit, duplicate, or delete.",
        ]
        for line in lines:
            tk.Label(body, text=line, bg=BG, fg=FG, font=("Segoe UI", 10),
                     anchor="w", justify="left").pack(anchor="w", pady=1)
        ttk.Button(body, text="Close", command=dlg.destroy).pack(anchor="e", pady=(16, 0))
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.update_idletasks()
        dlg.geometry(f"+{self.winfo_rootx() + 90}+{self.winfo_rooty() + 80}")
        dlg.focus_set()

    # ── autofill subsystem ────────────────────────────────────────────────

    def _sync_option_vars(self) -> None:
        if not hasattr(self, "_blur_var"):
            return
        self._blur_var.set(bool(self._settings.blur_secrets))
        self._idle_menu_var.set(int(self._settings.idle_lock_secs))
        self._clip_menu_var.set(int(self._settings.clip_clear_secs))

    def _renew_password(self) -> None:
        """Replace the open entry's password with a new 25-character one."""
        if not self._master_pw:
            messagebox.showinfo("Renew", "Unlock the vault first.", parent=self)
            return
        if self._active_tab != "passwords" or self._sel_idx < 0:
            messagebox.showinfo("Renew", "Open a password entry first.", parent=self)
            return
        ent = self._passwords[self._sel_idx]
        if not messagebox.askyesno(
            "Renew",
            f"Replace the password for {ent.domain} with a new 25-character password?\n\n"
            "The entry is saved, and the new password is copied.",
            parent=self,
        ):
            return
        new_pw = random_password(25)
        self._passwords[self._sel_idx] = replace_site_password(ent, new_pw)
        self._autosave_silent()
        self._load_detail(self._sel_idx)
        self._copy(new_pw)
        self._set_status("Password renewed and saved. Copied.")

    def _on_blur_toggle(self) -> None:
        self._settings.blur_secrets = bool(self._blur_var.get())
        self._persist_settings()
        if self._master_pw and self._sel_idx >= 0 and getattr(self, "_detail_inner", None) is not None:
            self._load_detail(self._sel_idx)

    def _on_idle_choice(self) -> None:
        self._settings.idle_lock_secs = int(self._idle_menu_var.get())
        self._persist_settings()
        self._reset_idle()

    def _on_clip_choice(self) -> None:
        self._settings.clip_clear_secs = int(self._clip_menu_var.get())
        self._persist_settings()

    def _paint_autofill_btn(self) -> None:
        on = bool(self._autofill_enabled)
        self._autofill_btn_var.set("AutoFill on" if on else "AutoFill off")
        btn = getattr(self, "_autofill_btn", None)
        if btn is None:
            return
        try:
            btn.config(fg=ACCENT if on else MUTED)
        except tk.TclError:
            pass

    def _start_autofill(self) -> None:
        if not self._autofill_enabled:
            return
        if self._hud is None:
            self._hud = AutofillHUD(
                self,
                copy_fn=self._copy,
                hide_ms=self._settings.hud_hide_secs * 1000,
                activity_fn=self._reset_idle,
            )
        else:
            self._hud.set_hide_ms(self._settings.hud_hide_secs * 1000)
            self._hud.show()
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        self._watcher = BrowserWatcher(
            after_fn=self.after,
            on_change=self._on_browser_domain,
            on_clear=self._on_browser_gone,
        )
        self._watcher.reset()
        self._watcher.start()
        self._paint_autofill_btn()

    def _stop_autofill(self) -> None:
        if self._watcher:
            self._watcher.stop()
            self._watcher = None
        if self._hud:
            self._hud.hide()

    def _toggle_autofill(self) -> None:
        self._autofill_enabled = not self._autofill_enabled
        self._settings.autofill_enabled = self._autofill_enabled
        self._persist_settings()
        if self._autofill_enabled:
            self._start_autofill()
            self._set_status("AutoFill enabled — watches browser for matching domains.")
        else:
            self._stop_autofill()
            self._paint_autofill_btn()
            self._set_status("AutoFill disabled.")

    def _on_browser_domain(self, domain: str, hwnd: int) -> None:
        """Called on main thread when the active browser tab changes."""
        if not self._autofill_enabled or not self._master_pw:
            return
        matches = hud_find_matches(domain, self._passwords)
        if self._hud:
            self._hud.update(domain, matches, hwnd)
        if matches:
            self._set_status(
                f"🔑 AutoFill: {len(matches)} match(es) for '{domain}' — "
                "focus a field in the browser, then click ▶ Fill"
            )
        elif self._hud and not self._hud.is_visible():
            self._set_status(f"AutoFill: no vault entries match '{domain}'.")

    def _on_browser_gone(self) -> None:
        """Called when the browser is no longer the foreground window."""
        if self._hud:
            self._hud.hide()

    def _on_close(self) -> None:
        if self._master_pw:
            self._autosave_silent()
        self._persist_settings()
        self._stop_autofill()
        if self._hud is not None:
            self._hud.destroy()
            self._hud = None
        self._cancel_clip_timer(clear=True, notice=False)
        self._cancel_idle()
        self._wipe_memory()
        self.destroy()


# ── helpers outside class ─────────────────────────────────────────────────────

def _pw_to(e: SiteEntry) -> dict[str, Any]:
    return {"domain": e.domain, "lines": [[a, b] for a, b in e.lines]}


def _normalize_site(ent: SiteEntry) -> SiteEntry:
    lines: list[tuple[str, str]] = []
    for key, val in ent.lines:
        if _is_multiline(key) and val not in _NULL_VALS:
            val = normalize_code_lines(val) or val
        lines.append((key, val))
    return SiteEntry(domain=ent.domain, lines=lines)


def _pw_from(d: dict[str, Any]) -> SiteEntry:
    ent = SiteEntry(domain=d["domain"], lines=[tuple(x) for x in d.get("lines", [])])
    return _normalize_site(ent)


def _copy_name(name: str) -> str:
    name = (name or "Item").rstrip()
    return f"{name} (copy)"


def _clone_item(item: Any) -> Any:
    if isinstance(item, SiteEntry):
        return SiteEntry(domain=_copy_name(item.domain), lines=list(item.lines))
    if isinstance(item, TotpAccount):
        return dc_replace(item, id="", label=_copy_name(item.label))
    if isinstance(item, CardEntry):
        return dc_replace(item, name=_copy_name(item.name))
    if isinstance(item, AddressEntry):
        return dc_replace(item, label=_copy_name(item.label))
    if isinstance(item, LoginGroup):
        return dc_replace(item, via=_copy_name(item.via), sites=list(item.sites))
    if isinstance(item, ImageEntry):
        return dc_replace(item, name=_copy_name(item.name))
    raise TypeError(f"Cannot duplicate {type(item)!r}")


def _site_value(ent: SiteEntry, key: str) -> str:
    for k, v in ent.lines:
        if k == key and v not in _NULL_VALS:
            return v
    return ""


def _copy_actions(item: Any) -> list[tuple[str, str]]:
    """Primary copy action first (used by Ctrl+C)."""
    if isinstance(item, SiteEntry):
        return [
            ("Copy password  Ctrl+C", _site_value(item, "Website Password")),
            ("Copy username",         _site_value(item, "Website Username")),
            ("Copy email",            _site_value(item, "Website Email")),
        ]
    if isinstance(item, TotpAccount):
        try:
            code = current_code(item)
        except ValueError:
            code = ""
        return [("Copy code  Ctrl+C", code)]
    if isinstance(item, CardEntry):
        return [
            ("Copy number  Ctrl+C", item.number),
            ("Copy CVV",            item.cvv),
            ("Copy expiry",         item.expiry),
        ]
    if isinstance(item, AddressEntry):
        return [("Copy address  Ctrl+C", item.full_address())]
    if isinstance(item, LoginGroup):
        return [("Copy email  Ctrl+C", item.email)]
    return []


def _item_label(item: Any) -> str:
    if isinstance(item, SiteEntry):   return item.domain
    if isinstance(item, TotpAccount): return item.display_name()
    if isinstance(item, CardEntry):   return item.name
    if isinstance(item, AddressEntry):return item.label
    if isinstance(item, LoginGroup):  return item.display_name()
    if isinstance(item, ImageEntry):  return item.name
    return str(item)


def _item_title(item: Any) -> str:
    """First line of a list row. Login and 2FA keep the long bit for the line under it."""
    if isinstance(item, LoginGroup):
        return f"via {item.via}" if item.via else "Login"
    if isinstance(item, TotpAccount):
        label = item.label.strip()
        issuer = item.issuer.strip()
        if issuer and label and issuer.lower() != label.lower():
            return label
        return item.display_name()
    return _item_label(item)


def _item_subtitle(item: Any) -> str:
    """Second muted line: email, last four, issuer, or the place."""
    if isinstance(item, SiteEntry):
        return _site_value(item, "Website Email") or _site_value(item, "Website Username")
    if isinstance(item, TotpAccount):
        issuer = item.issuer.strip()
        label = item.label.strip()
        if issuer and label and issuer.lower() != label.lower():
            return issuer
        return item.category.strip()
    if isinstance(item, CardEntry):
        digits = "".join(ch for ch in item.number if ch.isdigit())
        if len(digits) >= 4:
            return f"•••• {digits[-4:]}"
        return item.bank or item.card_type
    if isinstance(item, AddressEntry):
        place = ", ".join(part for part in (item.city, item.state) if part)
        return place or item.line1
    if isinstance(item, LoginGroup):
        return item.email
    if isinstance(item, ImageEntry):
        return item.category
    return ""


def _item_haystack(item: Any) -> str:
    if isinstance(item, SiteEntry):
        return item.domain + " " + " ".join(v for _, v in item.lines)
    if isinstance(item, TotpAccount):
        return f"{item.issuer} {item.label} {item.category} {item.display_name()}"
    if isinstance(item, CardEntry):
        return f"{item.name} {item.card_type} {item.bank} {item.notes}"
    if isinstance(item, AddressEntry):
        return f"{item.label} {item.line1} {item.line2} {item.city} {item.state} {item.zipcode} {item.country} {item.notes}"
    if isinstance(item, LoginGroup):
        return f"{item.via} {item.email} {' '.join(item.sites)} {item.notes}"
    if isinstance(item, ImageEntry):
        return f"{item.name} {item.category} {item.notes}"
    return ""


def _load_runtime() -> None:
    """Import crypto, images, and autofill after the window is visible."""
    global PIL_OK, Image, ImageTk
    global decrypt_vault, encrypt_vault, restore_vault_from_backup
    global save_vault_blob, vault_backup_path
    global BrowserWatcher, AutofillHUD, hud_find_matches

    import vault_crypto as _vc
    from autofill_hud import AutofillHUD as _AutofillHUD
    from autofill_hud import find_matches as _hud_find_matches
    from browser_watch import BrowserWatcher as _BrowserWatcher

    decrypt_vault = _vc.decrypt_vault
    encrypt_vault = _vc.encrypt_vault
    restore_vault_from_backup = _vc.restore_vault_from_backup
    save_vault_blob = _vc.save_vault_blob
    vault_backup_path = _vc.vault_backup_path
    BrowserWatcher = _BrowserWatcher
    AutofillHUD = _AutofillHUD
    hud_find_matches = _hud_find_matches
    try:
        from PIL import Image as _Image
        from PIL import ImageTk as _ImageTk
    except ImportError:
        PIL_OK = False
    else:
        Image = _Image
        ImageTk = _ImageTk
        PIL_OK = True


def main() -> None:
    app = VaultApp()
    app.lift()
    app.update_idletasks()
    app.update()
    if not app.winfo_exists():
        return
    try:
        _load_runtime()
    except Exception as exc:
        messagebox.showerror(
            "VaultPass",
            f"Could not load vault components.\n\n{exc}",
        )
        app.destroy()
        return
    app._main_frame = app._build_main_screen()
    app.mainloop()


if __name__ == "__main__":
    main()
