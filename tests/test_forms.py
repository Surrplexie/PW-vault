"""Short forms, blank-versus-NULL, and wheel step sizes."""

from __future__ import annotations

import tkinter as tk
import unittest

from main import (
    TEMPLATE_FIELDS,
    EntryDialog,
    _RowList,
    _blank_if_null,
    _item_subtitle,
    _item_title,
    _scroll_target,
    _stored_field,
    _wheel_steps,
)
from vault_format import SiteEntry
from vault_items import AddressEntry, CardEntry, ImageEntry, LoginGroup
from vault_totp import TotpAccount


class FieldValueTests(unittest.TestCase):
    def test_blank_display_and_null_on_save(self) -> None:
        self.assertEqual(_blank_if_null("NULL"), "")
        self.assertEqual(_blank_if_null("NULLAAA"), "")
        self.assertEqual(_blank_if_null("secret"), "secret")
        self.assertEqual(_stored_field(""), "NULL")
        self.assertEqual(_stored_field("  "), "NULL")
        self.assertEqual(_stored_field("ada"), "ada")

    def test_wheel_steps_include_small_trackpad_deltas(self) -> None:
        self.assertEqual(_wheel_steps(0), 0)
        self.assertEqual(_wheel_steps(120), -1)
        self.assertEqual(_wheel_steps(-120), 1)
        self.assertEqual(_wheel_steps(240), -2)
        self.assertEqual(_wheel_steps(1), -1)
        self.assertEqual(_wheel_steps(-40), 1)


class ScrollTargetTests(unittest.TestCase):
    def test_label_over_a_tall_canvas_scrolls_the_canvas(self) -> None:
        root = tk.Tk()
        root.withdraw()
        try:
            canvas = tk.Canvas(root, height=40, width=80)
            inner = tk.Frame(canvas)
            label = tk.Label(inner, text="value")
            label.pack()
            tk.Frame(inner, height=200).pack()
            canvas.create_window((0, 0), window=inner, anchor="nw")
            canvas.update_idletasks()
            canvas.configure(scrollregion=canvas.bbox("all"))
            self.assertIs(canvas, _scroll_target(label))
        finally:
            root.destroy()


class ListRowTests(unittest.TestCase):
    def test_second_line_is_the_bit_that_used_to_clip(self) -> None:
        login = LoginGroup(via="Apple", email="kaibmorgan1@protonmail.com")
        self.assertEqual(_item_title(login), "via Apple")
        self.assertEqual(_item_subtitle(login), "kaibmorgan1@protonmail.com")
        card = CardEntry(name="Chase", number="4111111111114242")
        self.assertEqual(_item_title(card), "Chase")
        self.assertEqual(_item_subtitle(card), "•••• 4242")
        totp = TotpAccount(issuer="GitHub", label="ada@example.com", secret=b"12345678901234567890")
        self.assertEqual(_item_title(totp), "ada@example.com")
        self.assertEqual(_item_subtitle(totp), "GitHub")
        site = SiteEntry(domain="Example", lines=[
            ("Website Email", "ada@example.com"),
            ("Website Username", "ada"),
        ])
        self.assertEqual(_item_subtitle(site), "ada@example.com")
        home = AddressEntry(label="Home", line1="1 Main", city="Austin", state="TX")
        self.assertEqual(_item_subtitle(home), "Austin, TX")
        image = ImageEntry(name="License", category="ID")
        self.assertEqual(_item_subtitle(image), "ID")

    def test_row_list_keeps_title_and_subtitle(self) -> None:
        root = tk.Tk()
        root.withdraw()
        try:
            picked: list[int] = []
            rows = _RowList(root, on_select=lambda: picked.append(1),
                            on_context=lambda _e: None, on_open=lambda: None)
            rows.insert(tk.END, "via Apple", "ada@example.com", "#cdd6f4")
            rows.update_idletasks()
            self.assertEqual(rows.size(), 1)
            self.assertEqual(rows._rows[0]._title_lbl.cget("text"), "via Apple")
            self.assertEqual(rows._rows[0]._sub_lbl.cget("text"), "ada@example.com")
            rows.selection_set(0)
            self.assertEqual(rows.curselection(), (0,))
        finally:
            root.destroy()


class EntryDialogTests(unittest.TestCase):
    def test_blank_password_fields_save_as_null(self) -> None:
        root = tk.Tk()
        root.withdraw()
        dlg = EntryDialog(root)
        dlg.withdraw()
        try:
            dlg.domain_var.set("example.com")
            dlg._save()
            saved = dict(dlg.result.lines)
            self.assertEqual(saved["Website Username"], "NULL")
            self.assertEqual(saved["Website Password"], "NULL")
            self.assertEqual(saved["Website Email"], "NULL")
            self.assertEqual(saved["Website Phone Number"], "NULL")
            self.assertEqual(
                {key for key, _secret in TEMPLATE_FIELDS},
                set(saved),
            )
            root.update()
        finally:
            dlg.destroy()
            root.update()
            root.destroy()


if __name__ == "__main__":
    unittest.main()
