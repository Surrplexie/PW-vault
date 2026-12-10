# VaultPass

**VaultPass** is a fully offline, single-file password manager for **Windows and Linux**. It stores passwords, 2FA codes, payment cards, addresses, login groups, and images — all encrypted locally on your machine. No cloud. No accounts. No telemetry.

> **Personal-use software.** VaultPass is built and maintained for personal use. It is shared as-is, with no guarantees of fitness for any particular purpose. See the [Legal Disclaimer](#legal-disclaimer) and [License](#license) sections before use.

---

## Table of Contents

- [Features](#features)
- [Platform Support](#platform-support)
- [Download & Install](#download--install)
- [Running from Source](#running-from-source)
- [Building the Executable](#building-the-executable)
- [Usage Guide](#usage-guide)
  - [Creating / Opening a Vault](#creating--opening-a-vault)
  - [Passwords Tab](#passwords-tab)
  - [2FA Tab](#2fa-tab)
  - [Cards Tab](#cards-tab)
  - [Addresses Tab](#addresses-tab)
  - [Login Via Tab](#login-via-tab)
  - [Images Tab](#images-tab)
  - [Search Syntax](#search-syntax)
  - [Autofill HUD](#autofill-hud)
- [Vault File](#vault-file)
- [Security Model](#security-model)
- [Legal Disclaimer](#legal-disclaimer)
- [License](#license)

---

## Features

| Category | Details |
|---|---|
| **Encryption** | PBKDF2-HMAC-SHA256 (480,000 iterations) + Fernet symmetric encryption |
| **Vault format** | Single `.vpm` binary file — fully portable |
| **Tabs** | Passwords, 2FA, Cards, Addresses, Login Via, Images |
| **2FA** | TOTP codes in the same vault. Import a custom2fa file once from the File menu |
| **Forms** | Common fields first. Phone, recovery, CVV, and notes sit behind More fields |
| **Lists** | Each row is a name plus a second line: email, card last four, 2FA issuer, or city |
| **Copy** | Click a shown value. Click hidden password dots to show it, then click the password to copy it. A Copy button stays on the 2FA code, the card number, and the full address |
| **Autofill** | Browser-aware overlay HUD — pastes directly into the focused field without stealing focus |
| **Browser detection** | Chrome, Edge, Brave, Opera GX, Firefox, Waterfox, Librewolf (Win32 on Windows; xdotool on Linux) |
| **Search** | Advanced query syntax with field filters, AND/OR/NOT, wildcards |
| **Clipboard safety** | Status says Copied, then the clipboard clears (30 seconds by default, change it under Options) |
| **Offline** | Zero network access — everything stays on your machine |
| **Single executable** | One file — no installer, no Python required (`VaultPass.exe` on Windows, `VaultPass` binary on Linux) |
| **Platform** | Windows 10/11 · Linux (X11 / XWayland) |

---

## Platform Support

| Feature | Windows 10/11 | Linux (X11 / XWayland) |
|---|---|---|
| Core vault (all tabs) | ✅ | ✅ |
| Autofill HUD overlay | ✅ Native (Win32) | ✅ Requires `xdotool` |
| Browser domain detection | ✅ Native (Win32) | ✅ Requires `xdotool` |
| ▶ Fill (paste injection) | ✅ Native (SendInput) | ✅ Requires `xdotool` |
| Pure Wayland (no XWayland) | — | ⚠️ Autofill unavailable; core vault works |

> **Linux autofill** depends on `xdotool` for reading the active window and injecting Ctrl+V. Install it once with:
> ```bash
> sudo apt install xdotool        # Debian / Ubuntu / Mint
> sudo dnf install xdotool        # Fedora / RHEL
> sudo pacman -S xdotool          # Arch / Manjaro
> ```
> If `xdotool` is not installed, the **▶ Fill** button silently degrades to copy-only. All other vault features work without it.

---

## Download & Install

Pre-built binaries for Windows and Linux are available on the [**Releases page**](https://github.com/Surrplexie/PW-vault/releases).

### Windows

1. Go to [https://github.com/Surrplexie/PW-vault/releases](https://github.com/Surrplexie/PW-vault/releases)
2. Under the latest release, download **`VaultPass.exe`**
3. Place `VaultPass.exe` in a folder you keep. Downloads, Desktop, and Temp work, and the app says so once, because the vault file is stored next to the exe
4. Double-click to run. The first open of a new build unpacks once. Later opens reuse that cache. No installer

`!vault.vpm` and `vaultpass.settings.json` are created beside the exe. The settings file is preferences only (clipboard time, idle lock, blur, last vault path). It is not your vault. Move `VaultPass.exe` and `!vault.vpm` together if you put them somewhere else.

> **SmartScreen warning:** Windows Defender or SmartScreen may flag an unsigned executable. This is expected for personal-use software. Right-click → **Properties** → **Unblock**, or click **More info → Run anyway** in SmartScreen if you trust the source.

### Linux

1. Go to [https://github.com/Surrplexie/PW-vault/releases](https://github.com/Surrplexie/PW-vault/releases)
2. Under the latest release, download **`VaultPass`** (the Linux binary)
3. Open a terminal where you saved it and make it executable:

```bash
chmod +x VaultPass
./VaultPass
```

4. (Optional but recommended) install `xdotool` for autofill support:

```bash
sudo apt install xdotool    # Debian / Ubuntu / Mint
```

> **Linux note:** The binary is built against a specific glibc version. If it doesn't run on your distro, [build from source](#building-the-executable) instead — it takes under a minute.

Your vault file (`!vault.vpm`) will be created in the **same folder as the binary** the first time you save.

---

## Running from Source

**Requirements:** Python 3.11+

### Windows

```bat
:: 1. Clone the repository
git clone https://github.com/Surrplexie/PW-vault.git
cd PW-vault

:: 2. (Optional) create a virtual environment
python -m venv .venv
.venv\Scripts\activate

:: 3. Install dependencies
pip install -r requirements.txt

:: 4. Run
python main.py
```

### Linux

```bash
# 1. Install system dependencies (once)
sudo apt install python3 python3-pip python3-tk xdotool
# Fedora: sudo dnf install python3 python3-pip python3-tkinter xdotool
# Arch:   sudo pacman -S python python-pip tk xdotool

# 2. Clone the repository
git clone https://github.com/Surrplexie/PW-vault.git
cd PW-vault

# 3. (Optional) create a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 4. Install Python dependencies
pip3 install -r requirements.txt

# 5. Run
python3 main.py
```

`requirements.txt` contains:
```
cryptography>=42.0.0
Pillow>=10.0.0
uiautomation>=2.0.18; sys_platform == "win32"
```

`uiautomation` is Windows-only. It lets autofill read the browser address bar. The vault itself runs without it.

---

## Building the Executable

### Windows

`build_exe.bat` builds a single `dist\VaultPass.exe`.

The first time you open a new build, it unpacks its runtime once (a short "Preparing VaultPass" window) into your local app data. Opening that same exe after that skips the unpack. The vault file (`!vault.vpm`) and settings stay in the folder where `VaultPass.exe` lives.

### Linux

```bash
chmod +x build_linux.sh
./build_linux.sh
```

This installs dependencies and runs:
```bash
python3 -m PyInstaller --onefile --noconsole --name VaultPass --clean main.py
```

Output: `dist/VaultPass`

> **Prerequisite:** `python3-tk` must be installed system-wide before building (`sudo apt install python3-tk`). PyInstaller bundles everything else.

---

## Usage Guide

### Creating / Opening a Vault

- On first launch, VaultPass will prompt you to **set a master password** and create a new vault.
- On subsequent launches, you enter your master password to **unlock** the existing vault.
- The unlock screen shows the vault path and **Open folder**.
- The same master password unlocks passwords and 2FA. There is no second passphrase.
- You can also **open a different vault file** from the File menu. On close, VaultPass writes the vault beside the exe you opened. A newer vault found somewhere else is copied onto that file once, and the previous local file is kept as `.bak`.

The window is a horizontal tab row, a list on the left, and the entry on the right. The mouse wheel and trackpad scroll the list, the detail pane, and dialogs. An empty tab says what it is for and has **Add** in that space. Help → About uses the same dark window as the rest of the app.

**Options** holds Renew, Blur secrets (off by default), idle lock, and how long the clipboard keeps a copy. **File** holds import, export, settings, the password generator, and changing the master password.

Click a value that is on screen to copy it. The status line says **Copied** until the clipboard timer clears it. With Blur secrets on, the password is dots: click the dots to show it, then click the password to copy it. With Blur secrets off, the password is already on screen and that click copies it. There is no Copy button on the password row. The eye still hides or shows a secret. Phone numbers are never blurred.

**Options → Renew** asks once, then replaces the open password entry with a new 25-character password, saves the vault, and copies that password. It does nothing until a password entry is open.

> There is no password recovery. If you forget your master password, your vault data is unrecoverable. Keep your master password somewhere safe.

---

### Passwords Tab

Each password entry contains the following fields:

| Field | Notes |
|---|---|
| Website Login Using | The site or service name |
| Account Type | e.g. Personal, Work, Gaming |
| Website Username | Your login username |
| Website Password | Shown unless Blur secrets is on. Click the dots to show it, or click the shown password to copy it |
| Website Email | Email used to register. Shown on the list under the site name |
| Website Phone Number | Linked phone number. Not treated as a secret |
| Acc Sec. — 2FA | `yes` when this account uses 2FA. If a 2FA account has the same name, click **yes** to copy the current code. The code stays off this tab |
| Acc Sec. — Phrase/Seed | Recovery or seed phrase (sensitive). One item per line |
| Acc Sec. — Linked Accounts | OAuth or SSO connections |
| Acc Sec. — Extended Recovery | Backup codes, security questions. One item per line |
| Add. Data. — Slot A/B/C | Free-form extra fields. One item per line |

A new entry asks for the site, username, password, and email. Phone, recovery, extra slots, and custom fields are behind **More fields**, which opens on its own when an existing entry already uses them. An empty box stays empty on screen. Saving a blank field still stores `NULL`, so older entries stay compatible.

Pasting several codes, seeds, or UUIDs keeps one item per line.

---

### 2FA Tab

Time-based codes live in the vault with everything else.

- The current code is on screen, with the seconds left under it
- Click the code, or use Copy, to put it on the clipboard
- On a password entry, **2FA (Two-Factor)** set to `yes` copies that same code when the 2FA account name matches the entry. The Passwords tab does not switch, and it does not show the code
- Add an account by hand, or use **File → Import 2FA vault…** to read a custom2fa file (`accounts.c2fa` or `!2fa`)
- Import tries the VaultPass master password first, then asks for the old 2FA password if that fails
- The original 2FA file is left where it was
- The list shows the account, with the issuer on the second line when the two names differ

Webcam QR, a second backup passphrase, and the old 2FA app itself are not part of VaultPass.

---

### Cards Tab

Stores payment card details. The form leads with the label, type, number, and expiry. CVV, PIN, bank, and notes are behind More fields.

- Card name (e.g. "Chase Debit")
- Card type: Debit / Credit / Prepaid / Gift / Other
- Card number, shown masked, with an eye and one Copy button
- Expiry, CVV, PIN
- Issuing bank
- Notes

The list shows the card name and the last four digits.

---

### Addresses Tab

Stores physical addresses with labels (Home, Work, Billing, etc.). The form leads with the label, street, city, state, and ZIP. Apartment, country, and notes are behind More fields.

- Street address lines 1 & 2
- City, State/Province, Postal code, Country
- Notes

The detail shows the full address once, with one Copy button. Click any line to copy that line. The list shows the label, then the city and state.

---

### Login Via Tab

Groups accounts that share a login provider (e.g. "Login with Google"). The form asks for the provider, the email, and the sites. Notes are behind More fields. The list shows `via Apple` with the full email on the second line.

---

### Images Tab

Stores images directly inside the encrypted vault (e.g. photos of IDs, insurance cards). Images are base64-encoded into the vault file. A warning is shown for images larger than 1 MB to keep vault size reasonable. An empty Images tab explains that and offers Add. The add window stays short.

---

### Search Syntax

VaultPass includes a powerful search engine. Type queries into the search bar on any tab.

| Syntax | Meaning |
|---|---|
| `github` | Substring match anywhere |
| `"my exact phrase"` | Literal phrase (with spaces) |
| `domain:github` | Match only in the site domain |
| `email:gmail` | Match in the email field |
| `pass:hunter` | Match in password field |
| `2fa:yes` | Match in 2FA field |
| `field:*` | Field has a real value (not empty/NULL) |
| `-word` | Exclude entries matching word (NOT) |
| `NOT word` | Same as `-word` |
| `word1 word2` | AND — both must match |
| `word1 OR word2` | OR — either must match |
| `word1 \| word2` | Same as OR |

**Field aliases:**

`domain` / `site` / `url` · `email` / `mail` · `user` / `username` / `login` · `pass` / `pw` / `password` · `phone` · `2fa` / `mfa` / `otp` · `phrase` / `seed` · `recovery` · `type` · `linked` · `slot` / `slot-a` / `slot-b` / `slot-c`

**Examples:**
```
pass:* -2fa:yes          → has a password AND does not have 2FA set
domain:git email:me      → site contains "git" AND email contains "me"
github OR gitlab         → either domain
```

---

### Autofill HUD

When you switch to a browser window with a recognized domain, a small floating overlay appears near your cursor:

- Shows up to 3 matching vault entries, ranked by domain similarity
- Displays Username, Email, Password, and Phone (if set)
- Click **Fill** to paste the value directly into the focused browser input field — without stealing focus from the browser
- The overlay auto-hides after **20 seconds** of no interaction
- The header bar can be dragged to reposition it

**Supported browsers:**

| Platform | Browsers |
|---|---|
| Windows | Chrome, Edge, Brave, Opera GX, Vivaldi, Firefox, Waterfox, Librewolf |
| Linux (X11) | Chrome, Chromium, Brave, Firefox, Waterfox, Librewolf, Edge, Opera, Vivaldi, Epiphany |

> **Linux:** Autofill requires `xdotool`. Pure Wayland sessions (without XWayland) are not supported for autofill — the core vault still works fully.

---

## Vault File

| Detail | Value |
|---|---|
| Default filename | `!vault.vpm` |
| Default location | Same folder as `VaultPass.exe` / `VaultPass` binary (or `main.py` when running from source) |
| Settings | `vaultpass.settings.json` in that same folder. Preferences only, not secrets |
| Format | Binary: `VAULT1` header + 16-byte random salt + Fernet-encrypted JSON (vault version 3, including the 2FA list) |
| Extension | `.vpm` (VaultPass Module) |

You can back up your vault by simply copying the `.vpm` file. The file is encrypted and safe to store on a USB drive, cloud folder, etc. — it cannot be read without your master password.

On each save, VaultPass keeps one automatic backup alongside the vault: `!vault.vpm.bak` holds the previous version (same folder, same encryption). If a save is interrupted, the main `.vpm` file should remain intact; you can also restore from the `.bak` by renaming it.

> `.vpm` and `.vpm.bak` files are excluded from version control by `.gitignore` — your vault will never be accidentally committed to a repository.

---

## Security Model

- **Key derivation:** PBKDF2-HMAC-SHA256 with 480,000 iterations and a 16-byte random salt per save
- **Encryption:** Fernet (AES-128-CBC + HMAC-SHA256) from the `cryptography` library
- **Salt:** Re-generated on every save — each saved file has a unique salt
- **Atomic saves:** Each save writes to a temp file in the same folder, then replaces the vault in one step; the previous vault is copied to `<name>.bak` first
- **No master password storage:** The password is never written to disk in any form; it only exists in memory for the duration of the session
- **Clipboard:** Copies are purged after the time set under Options (30 seconds by default). Keep and Clear now sit in the status bar
- **Blur:** Passwords, seeds, recovery codes, CVV, and PIN can start hidden. That option is off by default. Phone numbers stay visible either way
- **No network:** VaultPass makes zero outbound network requests

**Limitations to be aware of:**
- VaultPass does not protect against keyloggers, malware, or a compromised OS — it is only as secure as your machine
- There is no two-factor authentication on the vault itself
- Clipboard injection during the 30-second window is possible if malware is present

---

## Legal Disclaimer

> **READ BEFORE USE**
>
> VaultPass is personal-use software provided **"as is"**, without warranty of any kind, express or implied. The author, **Surrplexie**, makes **no representations or warranties** regarding the accuracy, reliability, completeness, or suitability of this software for any purpose.
>
> **By downloading or using VaultPass, you agree that:**
>
> - This repo is **not responsible** for any loss of data, loss of access, corruption of vault files, security breaches, financial loss, or any other direct, indirect, incidental, special, or consequential damages arising from the use or inability to use this software.
> - This software is intended **strictly for personal use**. It is **not audited**, **not certified**, and **not recommended** for securing sensitive organizational, financial, medical, or legal data in a professional capacity.
> - You are solely responsible for keeping your master password secure. **There is no password reset or account recovery.** Lost passwords mean permanently lost data.
> - This repo provides **no guarantee of continued maintenance**, updates, or bug fixes.
> - Use of this software is **entirely at your own risk**.

---

## License

```
MIT License

Copyright (c) 2026 Surrplexie

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
