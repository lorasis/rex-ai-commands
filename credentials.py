"""OS-backed settings credentials. No plaintext or generic fallback store."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request


SERVICE = "rex-ai-commands.managed"
BROKER = Path(__file__).resolve().parent / "bin" / "rex-ai-openai"


class Problem(Exception):
    pass


def broker(mode, body=b"", timeout=24):
    try:
        out = subprocess.run([str(BROKER), mode], input=body, capture_output=True, timeout=timeout, check=True)
        reply = json.loads(out.stdout)
    except FileNotFoundError:
        raise Problem("Build the Mac credential helper first (see README).") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Problem("The Mac credential helper failed or timed out.") from None
    if not isinstance(reply, dict):
        raise Problem("The Mac credential helper returned an invalid response.")
    if reply.get("error") is not None:
        raise Problem(reply["error"])
    return reply


def linux(mode, value=None):
    args = {"read": ["lookup"], "set": ["store", "--label=Rex AI Command Search"],
            "remove": ["clear"]}[mode] + ["service", SERVICE, "account", "openai"]
    try:
        p = subprocess.run(["secret-tool", *args], input=value, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        raise Problem("Linux needs secret-tool and an unlocked Secret Service desktop keyring.") from None
    if p.returncode:
        raise Problem("No accessible managed key. Check the desktop Secret Service or save a key in Settings.")
    return p.stdout.rstrip(b"\n") if mode == "read" else None


def windows(mode, value=None):
    from ctypes import wintypes as w
    class Credential(ctypes.Structure):
        _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR), ("Comment", w.LPWSTR),
                    ("LastWritten", w.FILETIME), ("CredentialBlobSize", w.DWORD), ("CredentialBlob", ctypes.c_void_p),
                    ("Persist", w.DWORD), ("AttributeCount", w.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR)]
    api = ctypes.WinDLL("Advapi32", use_last_error=True)
    ptr = ctypes.POINTER(Credential)
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ptr)]
    api.CredWriteW.argtypes = [ptr, w.DWORD]
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    api.CredFree.argtypes = [ctypes.c_void_p]
    if mode == "read":
        result = ptr()
        if api.CredReadW(SERVICE, 1, 0, ctypes.byref(result)):
            try:
                return ctypes.string_at(result.contents.CredentialBlob, result.contents.CredentialBlobSize)
            finally:
                api.CredFree(result)
    elif mode == "set":
        buf = ctypes.create_string_buffer(value)
        record = Credential(Type=1, TargetName=SERVICE, UserName="openai", Persist=2,
                            CredentialBlobSize=len(value), CredentialBlob=ctypes.cast(buf, ctypes.c_void_p))
        if api.CredWriteW(ctypes.byref(record), 0):
            return
    elif mode == "remove":
        if api.CredDeleteW(SERVICE, 1, 0) or ctypes.get_last_error() == 1168:
            return
    raise Problem(f"Windows Credential Manager operation failed ({ctypes.get_last_error()}).")


def vault(mode, value=None):
    if sys.platform.startswith("linux"):
        return linux(mode, value)
    if sys.platform == "win32":
        return windows(mode, value)
    raise Problem("No secure credential backend for this platform.")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def https_open(req, timeout):
    return urllib.request.build_opener(NoRedirect).open(req, timeout=timeout)


def validate(key):
    req = urllib.request.Request("https://api.openai.com/v1/models",
                                 headers={"Authorization": "Bearer " + key.decode("ascii")})
    try:
        with https_open(req, timeout=12) as response:
            if response.status != 200:
                raise Problem("OpenAI authentication check failed.")
    except urllib.error.HTTPError as exc:
        exc.close()
        raise Problem(f"OpenAI returned HTTP {exc.code}.") from None
    except OSError:
        raise Problem("Could not reach OpenAI using verified HTTPS.") from None


def preferences_path():
    home = os.getenv("APPDATA") if sys.platform == "win32" else os.getenv("XDG_CONFIG_HOME")
    return (Path(home) if home else Path.home() / ".config") / "rex-ai-commands" / "settings.json"


def preferences():
    try:
        data = json.loads(preferences_path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        raise Problem("Cannot read the local non-secret settings file.") from None


def save_pref(name, value):
    import tempfile
    prefs = preferences()
    prefs[name] = value
    path = preferences_path()
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(prefs, f)
    os.replace(f.name, path)


def set_key(value):
    key = value.strip()
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise Problem("Paste a single complete API key.")
    raw = key.encode("ascii")
    if sys.platform == "darwin":
        broker("set", raw, timeout=90)
    else:
        validate(raw)
        vault("set", raw)
        if vault("read") != raw:
            raise Problem("Saved key could not be verified.")
    save_pref("credential", "managed")


def remove_key():
    if sys.platform == "darwin":
        broker("remove")
    else:
        vault("remove")
    save_pref("credential", "none")
