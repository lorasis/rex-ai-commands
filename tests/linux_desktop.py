"""Integration check for a disposable Linux desktop with Tk, D-Bus and Secret Service."""
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import credentials
import helper
import private_entry


def exercise(root, value):
    def walk(widget):
        for w in widget.winfo_children():
            yield w
            yield from walk(w)

    def enter():
        widgets = list(walk(root))
        field = next(w for w in widgets if w.winfo_class() == "Entry")
        assert field.winfo_viewable() and field.cget("show") == "*"
        if value is not None:
            field.insert(0, value)
        button = "Cancel" if value is None else "OK"
        next(w for w in widgets if w.winfo_class() == "Button" and w.cget("text") == button).invoke()
    root.after(250, enter)
    with patch("tkinter.Tk", return_value=root), patch("tkinter.messagebox.showinfo"), \
         patch("tkinter.messagebox.showerror", side_effect=AssertionError("Unexpected desktop error")):
        private_entry.desktop_dialog("set")


with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_CONFIG_HOME=d, OPENAI_API_KEY=""), \
     patch.object(credentials, "SERVICE", "rex-ai-smoke-" + uuid.uuid4().hex), patch("credentials.validate"):
    try:
        for value in ("first-fixture", "replacement-fixture", None):
            exercise(tk.Tk(), value)
            assert credentials.vault("read") == (value or "replacement-fixture").encode()
        assert helper.handle("settings", {})["source"] == "managed"
        assert "fixture" not in credentials.preferences_path().read_text()
        with patch("tkinter.messagebox.askyesno", return_value=False):
            private_entry.desktop_dialog("remove")
        assert credentials.vault("read") == b"replacement-fixture"
        with patch("tkinter.messagebox.askyesno", return_value=True), patch("tkinter.messagebox.showinfo"):
            private_entry.desktop_dialog("remove")
        assert helper.handle("settings", {})["source"] == "none"
        try:
            credentials.vault("read")
        except credentials.Problem:
            pass
        else:
            raise AssertionError("Credential was not removed")
        print("Linux: visible masked Tk entry, Secret Service save/replace/read, both cancellations and removal passed")
    finally:
        try:
            credentials.vault("remove")
        except credentials.Problem:
            pass
