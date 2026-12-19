"""Local-only credential dialog, never a Rex prompt or terminal input."""
import subprocess
import sys

import credentials


def darwin_dialog(mode):
    prompt = ('text returned of (display dialog "Paste your OpenAI Platform API key. '
              'It will be checked with OpenAI, then saved in your login Keychain." '
              'default answer "" with hidden answer buttons {"Cancel","Save"} '
              'default button "Save" cancel button "Cancel" with title "Rex AI Command Search")')
    if mode != "set":
        question = ("Remove the managed OpenAI key from this Mac? Your original key is not removed."
                    if mode == "remove" else "Use your existing rex-ai-commands Keychain item? "
                    "It will be verified with OpenAI and copied to the dedicated helper’s item.")
        prompt = ('display dialog "' + question + '" buttons {"Cancel","Continue"} default button "Cancel" '
                  'cancel button "Cancel" with title "Rex AI Command Search"')
    p = subprocess.run(["/usr/bin/osascript", "-e", prompt], capture_output=True)
    if p.returncode:
        return
    try:
        if mode == "remove":
            credentials.remove_key()
            msg = "Managed key removed. Return to Rex."
        else:
            if mode == "import-legacy":
                credentials.broker("import-legacy", timeout=120)
                credentials.save_pref("credential", "managed")
            else:
                credentials.set_key(p.stdout.decode().rstrip("\n"))
            msg = "Key saved and verified. Return to Rex."
    except (credentials.Problem, OSError) as e:
        msg = str(e) if isinstance(e, credentials.Problem) else "Could not save preferences."
    subprocess.run(["/usr/bin/osascript", "-e",
                    'on run argv\n display dialog (item 1 of argv) buttons {"OK"} '
                    'with title "Rex AI Command Search"\nend run', msg], stdout=subprocess.DEVNULL)


def desktop_dialog(mode):
    import tkinter as tk
    from tkinter import simpledialog, messagebox
    root = tk.Tk()
    root.withdraw()
    try:
        try:
            if mode == "remove":
                if not messagebox.askyesno("Rex AI Command Search", "Remove the managed key on this computer?",
                                           default="no", parent=root):
                    return
                credentials.remove_key()
                msg = "Managed key removed."
            else:
                value = simpledialog.askstring("Rex AI Command Search", "OpenAI API key (stored in your OS credential store):",
                                               show="*", parent=root)
                if value is None:
                    return
                credentials.set_key(value)
                msg = "Key saved and verified."
            messagebox.showinfo("Rex AI Command Search", msg, parent=root)
        except (credentials.Problem, OSError) as e:
            messagebox.showerror("Rex AI Command Search", str(e) if isinstance(e, credentials.Problem)
                                 else "Cannot save preferences.", parent=root)
    finally:
        root.destroy()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "set"
    if mode not in ("set", "remove") and not (mode == "import-legacy" and sys.platform == "darwin"):
        raise SystemExit("Unknown credential settings operation.")
    if sys.platform == "darwin":
        darwin_dialog(mode)
    else:
        desktop_dialog(mode)
