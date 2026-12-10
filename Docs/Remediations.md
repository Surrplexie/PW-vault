Dev logs rules; REM-1, REM-2 any of these terms are the new 'updates' like "Update 1", all major logs entered here. Note; REM-1.2, REM-1.4 etc. are only for GitHub commits and pushing, never named here.

## REM-1

## REM-2

## REM-3

**AutoFill HUD — render fix, login-page matching, address-bar URL detection** (2026-06-08)

### Problem
- HUD appeared as a blank dark square (top-left) with no labels or Fill buttons.
- Matching worked on main site pages (e.g. `pokemon.com/us`) but failed on login/SSO pages (e.g. `access.pokemon.com/login`, `accounts.paradoxplaza.com`) where the tab title is only a page name like “Pokémon Trainer Central”.
- Weak fuzzy matches (Patreon, wemod) appeared alongside correct entries on some domains.

### Root causes
1. Invalid Tk geometry string (`340+1562+60` instead of `WIDTHxHEIGHT+X+Y`) — window created at default tiny size with no room for widgets.
2. Domain detection relied on tab title only; login pages rarely include the hostname.
3. Unicode in titles (`Pokémon`) did not match ASCII vault entries (`pokemon.com`).
4. Fuzzy score floor was too low, allowing unrelated vault entries through.

### Changes
- **`autofill_hud.py`**
  - Fixed HUD sizing via `_place_window()` — proper `WxH+X+Y` after `update_idletasks()`.
  - Rebuilt match scoring: `_normalize()`, `_page_tokens()`, `_entry_names()`, subdomain/partial name matching.
  - `MIN_SCORE = 0.60` to drop weak false positives.
  - ASCII-safe UI labels (removed emoji/special chars that failed in some builds).
- **`browser_watch.py`**
  - Strip browser suffix (`- Brave`, `- Chrome`, etc.) before title parsing.
  - `_resolve_domain()` prefers address-bar hostname over tab title.
  - URL result cached per `(hwnd, title)` to limit UI Automation polling.
- **`browser_url.py`** *(new)*
  - Windows: read omnibox URL via `uiautomation` (`Address and search bar`).
  - `hostname_from_url()` — strips scheme, path, and query tokens (`?login_challenge=…` ignored).
- **`requirements.txt`** — `uiautomation>=2.0.18` (Windows only).
- **`build_exe.bat`** — PyInstaller hidden imports for `uiautomation` / `comtypes`.

### Behaviour after fix
| Context | Detected as | Matches `pokemon.com` entry |
|---|---|---|
| `pokemon.com/us` (title contains domain) | `pokemon.com` | Yes (100%) |
| `access.pokemon.com/login?…` (URL only) | `access.pokemon.com` | Yes (85%, subdomain) |
| `Welcome to Paradox - Brave` (title only) | `welcome to paradox` | Yes (`paradox.com`) |
| `Pokémon Trainer Central` (unicode title) | normalized → `pokemon` token | Yes |

### Build / run notes
```bat
pip install -r requirements.txt
python main.py
```
or `build_exe.bat` for `dist\VaultPass.exe`. Windows autofill URL detection requires `uiautomation`; without it, title-only matching still works but login pages are less reliable.

### Files touched
`autofill_hud.py`, `browser_watch.py`, `browser_url.py`, `requirements.txt`, `build_exe.bat`

## REM-4

**Atomic vault saves + `.bak` rotation** (2026-06-21)

### Problem
- `_autosave_silent()` wrote encrypted bytes directly to the vault path (`write_bytes`).
- A crash or power loss mid-write could truncate or corrupt the only on-disk copy of the vault.

### Changes
- **`vault_crypto.py`**
  - `save_vault_blob()` — write to a same-directory temp file, `fsync`, copy previous vault to `<name>.bak`, then `os.replace()` into place (with brief retries on Windows file-lock races).
  - `vault_backup_path()` — helper for the single rotating backup filename.
  - Removed unused `hashlib` import.
- **`main.py`** — `_autosave_silent()` now calls `save_vault_blob()` instead of direct `write_bytes`.
- **`.gitignore`** — ignore `*.vpm.bak` alongside `*.vpm`.
- **`tests/test_vault_crypto.py`** — round-trip crypto, backup rotation, and failed-replace cleanup.

### Behaviour after fix
| Scenario | Result |
|---|---|
| First save (new vault) | Atomic write; no `.bak` created |
| Subsequent saves | Previous vault copied to `!vault.vpm.bak`, then new blob replaces `!vault.vpm` atomically |
| Crash during write | Temp file may remain; existing `.vpm` (and `.bak` if present) stay intact |

### Build / run notes
```bat
pip install -r requirements.txt
python -m unittest discover -s tests -v
python main.py
```

### Files touched
`vault_crypto.py`, `main.py`, `.gitignore`, `tests/test_vault_crypto.py`

## REM-5

**Idle lock, settings, list QoL, clipboard countdown, backup restore** (2026-08-16)

### Problem
Daily use still required too many clicks, and locking the vault did not actually forget decrypted data. Timeouts were hardcoded, the `.bak` file had no restore UI, and the clipboard “clears in 30s” message never counted down.

### Changes
- **`vault_settings.py`** *(new)* — `vaultpass.settings.json` beside the app: clipboard clear, HUD auto-hide, idle lock, autofill default, last vault path.
- **`main.py`**
  - Idle auto-lock (default 10 min, configurable Off–30 min) plus **Ctrl+L**.
  - Lock / idle / exit wipe in-memory entries and destroy the HUD; clipboard is cleared.
  - Settings dialog (File → Settings… and toolbar).
  - List right-click menu: copy username/password/email (or card/address fields), Edit, Duplicate, Delete.
  - **Ctrl+C** copies the primary secret when focus is not in a text field; **Ctrl+D** duplicates.
  - Duplicate clones the selected item as `(copy)` and opens the editor.
  - Clipboard status ticks down with **Keep** / **Clear now**.
  - File → Restore from backup… writes `.bak` over the vault without rotating the backup.
  - Unlock screen **Show/Hide** for the master password; remembers last vault path.
- **`autofill_hud.py`** — HUD hide delay follows settings; Copy/Fill uses the app clipboard countdown and counts as activity.
- **`vault_crypto.py`** — `restore_vault_from_backup()`.
- **`.gitignore`** — `vaultpass.settings.json`.
- **Tests** — settings round-trip/clamp; backup restore without rotating `.bak`.

### Behaviour after change
| Action | Result |
|---|---|
| Walk away for the idle interval | Vault locks, RAM lists cleared, unlock screen shown |
| Copy a password | Status bar counts down; Keep keeps it until next copy or lock |
| Right-click a password | Copy password / username / email, Edit, Duplicate, Delete |
| File → Restore from backup | Current `.vpm` replaced with previous save; re-unlock required |

### Build / run notes
```bat
pip install -r requirements.txt
python -m unittest discover -s tests -v
python main.py
```

### Files touched
`vault_settings.py`, `main.py`, `autofill_hud.py`, `vault_crypto.py`, `.gitignore`, `tests/test_vault_settings.py`, `tests/test_vault_crypto.py`


## REM-9

**2FA in the vault, readable lists, and where the file lives** (2026-12-08)

Written up with the README so both match the app. The single-exe cache, saving the vault beside the exe, and keeping pasted codes on their own line were already on main. This note covers those and everything after them.

### Problem
- Recovery codes pasted into a one-line box collapsed onto a single line.
- The vault could reopen a copy on another drive instead of the file beside the exe.
- The single-file exe unpacked its runtime on every launch.
- 2FA lived in a second app. The window was one flat color, dropdowns painted as blank white boxes, and phone numbers were blurred.
- Add and edit forms were a long stack of boxes that already said NULL. Every value had its own Copy chip.
- The mouse wheel and trackpad did not move the list, the detail pane, or dialogs. You had to drag the bar.
- An empty tab only said "Select an entry, or use Add." Help → About opened a white system dialog that wrapped "Login Via" onto the next line.
- Login Via rows cut the email off. The unlock screen printed the vault path in small gray type, so a vault sitting in Downloads was easy to miss.

### Changes
- **`vault_format.py`** — pasted 2FA keys, seeds, and recovery codes stay one item per line. A line of concatenated UUIDs splits. Export keeps continuation lines.
- **`vault_settings.py`** — the vault written on close is the file beside the exe. A newer vault found elsewhere is copied onto that file once. `home_notice_seen` remembers that the Downloads / Desktop / Temp note was dismissed.
- **`packaging/`** — one exe still. The first open unpacks the runtime. Later opens reuse that cache. `VAULTPASS_HOME` is the folder of the exe you opened.
- **`vault_totp.py`** — TOTP accounts live in the vault (version 3). File → Import 2FA vault… reads a custom2fa file with the same master password, or asks for the old one. The original file is left in place.
- **`main.py`**
  - Horizontal tabs. Two-tone sidebar and detail. Options → Blur secrets is off by default. Phone numbers are not secrets. Readonly dropdowns use the same dark field as other boxes.
  - Password, card, address, and login forms lead with the fields you use. The rest sit behind More fields, which opens itself when those fields already have something. A blank box stays blank. A blank password field still saves as NULL.
  - Click a shown value to copy it. Status says Copied. One Copy button remains on the password, the 2FA code, the card number, and the full address.
  - Wheel and trackpad scroll the pane under the pointer, including a small pad nudge. A notes box with hidden lines scrolls itself first. The bar hides when the content already fits.
  - An empty tab says what it is for and has Add in that space. A search with no hits says so and offers Clear search. About is the same dark window as the rest of the app.
  - Each list row is a name plus a muted second line: email, card last four, 2FA issuer, or city and state. The list is wider so that line fits.
  - Unlock shows the vault path as a normal line with Open folder. If the exe is in Downloads, Desktop, or Temp, one note says the vault sits next to the exe and the two files should move together.

### Behaviour after change
| Action | Result |
|---|---|
| Paste several recovery codes | One code per line in the box and in the vault |
| Open the exe from Downloads | Vault file is `!vault.vpm` beside that exe. A one-time note explains that pairing |
| Unlock, Images tab, nothing saved | The pane says what images are for, with Add |
| Login Via row | `via Apple` on the first line, the full email on the second |
| Help → About | Dark window, no system dialog |
| Wheel or trackpad over the list or a dialog | That pane scrolls. Dragging the bar still works |

### Build / run notes
```bat
python -m unittest discover -s tests -v
python -m PyInstaller --noconfirm --distpath build\onedir --workpath build\pyi VaultPass.spec
python packaging\pack_single_exe.py
```
The single file is `dist\VaultPass.exe`. Close a running VaultPass before replacing the copy you launch. The first open of a new exe unpacks once.

### Files touched
`main.py`, `vault_format.py`, `vault_settings.py`, `vault_totp.py`, `packaging/VaultPassLauncher.cs`, `packaging/pack_single_exe.py`, `tests/test_forms.py`, `tests/test_vault_format.py`, `tests/test_vault_settings.py`, `tests/test_vault_totp.py`, `README.md`, `Docs/Remediations.md`


## REM-10

**Password click, Renew, and 2FA from the password entry** (2026-12-10)

### Problem
- The password row kept its own Copy button after every other field had moved to click-to-copy.
- With Blur secrets on, the dots were not a control. You had to use the eye, then Copy.
- Changing a password meant opening Edit, the generator, and Save as separate steps.
- A password entry that said 2FA `yes` could not produce the current code. You had to leave the entry, open the 2FA tab, and read the code there.

### Changes
- **`main.py`**
  - The password row has no Copy button. Clicking the dots shows the password. Clicking a password that is already on screen copies it. The eye still hides and shows it. The same click rule applies to other secrets on the entry, the card CVV, and the PIN.
  - Options → Renew asks once. On yes, the open password entry gets a new 25-character password (upper, lower, digits, and symbols), the vault is saved, and that password is copied. Renew does nothing until a password entry is open.
  - When **2FA (Two-Factor)** is exactly `yes` and a 2FA account name matches the entry (same name, or the site host such as `cloudflare.com` and an account named `cloudflare`), clicking `yes` copies the current code. The Passwords tab stays put, and the code is not drawn on that row.
- **`tests/test_forms.py`** — the 25-character password, the name match, dots that reveal, a shown password that copies, and a `yes` row that runs the code action.
- **`README.md`** — the copy, Renew, and 2FA notes match the window.

### Behaviour after change
| Action | Result |
|---|---|
| Blur secrets on, click the password dots | The password is shown. A second click copies it |
| Blur secrets off, click the password | The password is copied. There is no Copy button on that row |
| Options → Renew, then confirm, with an entry open | That entry's password is a new 25-character string, the vault is saved, and the password is on the clipboard |
| Options → Renew with no password entry open | A short note says to open one. Nothing is saved |
| Password field says `yes`, and the 2FA account has the same name | Click `yes`. The current code is copied. The tab does not change and the code is not shown there |
| Password field says `yes`, and no 2FA account matches | Click copies the word `yes`, the same as any other shown value |

### Build / run notes
```bat
python -m unittest discover -s tests -v
python -m PyInstaller --noconfirm --distpath build\onedir --workpath build\pyi VaultPass.spec
python packaging\pack_single_exe.py
```
The single file is `dist\VaultPass.exe`. A copy is left in the user Downloads folder. Close a running VaultPass before replacing the copy you launch. The first open of a new exe unpacks once.

### Files touched
`main.py`, `tests/test_forms.py`, `README.md`, `Docs/Remediations.md`
