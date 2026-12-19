"""Local helper for the Rex AI Command Search action (Python 3.9+)."""

import json
import http.client
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
import credentials
from credentials import Problem


BUNDLE = "/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"
PUBLIC = Path(__file__).with_name("mac-actions.txt").read_text(encoding="utf-8").splitlines()
DIRECTIONS = ("right", "left", "up", "down", "auto")
PRESETS = {name: (name, {}) for name in PUBLIC}
PRESETS.update({f"pane.split direction={d}": ("pane.split", {"direction": d}) for d in DIRECTIONS})
PLATFORM_SHELL = {"darwin": "macOS zsh", "win32": "Windows PowerShell"}.get(sys.platform, "Linux POSIX shell")
INSTRUCTIONS = (
    "Find up to 3 relevant shell commands or built-in Rex actions for the user's task. "
    "Do not force both kinds. Prefer Rex for pane or terminal UI requests. "
    "Shell results must be a single plain shell command line, not Markdown or a Rex invocation. "
    "For a Rex result use an exact entry from this public vocabulary: " + ", ".join(PRESETS) +
    ". Explain what each does in one short line, identifying destructive effects. "
    "Do not invent context, request secrets, or execute anything. Return no rows if uncertain."
)
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["rows"],
    "properties": {"rows": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["kind", "command", "summary"],
        "properties": {"kind": {"type": "string", "enum": ["Shell", "Rex"]},
                       "command": {"type": "string"}, "summary": {"type": "string"}},
    }}},
}


def line(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and value == value.strip() and value.isprintable())


def legacy_key():
    try:
        found = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", "rex-ai-commands", "-w"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, check=True)
        return found.stdout.decode().strip()
    except subprocess.TimeoutExpired:
        raise Problem("Keychain did not answer within 12 seconds. Unlock your login keychain and "
                      "retry. If macOS asks to read rex-ai-commands, choose Allow.") from None
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 44:
            raise Problem("Keychain item rex-ai-commands was not found.") from None
        raise Problem(f"Keychain refused the password lookup (status {exc.returncode}). "
                      "Unlock your login keychain and retry.") from None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise Problem("Could not read the rex-ai-commands password from your macOS Keychain.") from None


def source(keychain, prefs):
    if os.environ.get("OPENAI_API_KEY"):
        return "environment"
    if prefs.get("credential") == "managed":
        return "managed"
    if keychain and sys.platform == "darwin" and "credential" not in prefs:
        return "legacy Keychain"
    return "none"


def key_for(src):
    if src == "environment":
        return os.environ["OPENAI_API_KEY"]
    if src == "legacy Keychain":
        return legacy_key()
    if src == "managed" and sys.platform != "darwin":
        return credentials.vault("read").decode("ascii")
    raise Problem("Open AI Command Search: Settings… to add a key, or set OPENAI_API_KEY.")


def openai(query, model, keychain=False, remote=False):
    src = source(keychain, credentials.preferences())
    target = ("The terminal is on a remote host. Its OS is unknown; do not assume it matches the client. "
              "Prefer portable commands unless the user specifies an OS or shell."
              if remote else f"The local target is {PLATFORM_SHELL}.")
    payload = {"model": model, "instructions": f"{INSTRUCTIONS} {target}", "input": query, "store": False,
               "max_output_tokens": 1000, "text": {"format": {
                   "type": "json_schema", "name": "command_search", "strict": True, "schema": SCHEMA}}}
    try:
        if src == "managed" and sys.platform == "darwin":
            body = credentials.broker("search", json.dumps(payload).encode())
        else:
            key = key_for(src)
            req = urllib.request.Request("https://api.openai.com/v1/responses",
                                         data=json.dumps(payload).encode(), headers={
                                             "Authorization": "Bearer " + key, "Content-Type": "application/json"})
            with credentials.https_open(req, timeout=14) as response:
                body = json.loads(response.read(512 * 1024))
        if body.get("status") != "completed":
            raise Problem("OpenAI did not complete this search.")
        content = [c["text"] for msg in body["output"] if msg.get("type") == "message"
                   for c in msg["content"] if c.get("type") == "output_text"]
        return json.loads("".join(content))
    except urllib.error.HTTPError as exc:
        exc.close()
        raise Problem({401: "OpenAI rejected the API key.", 429: "OpenAI rate or quota limit reached."}
                      .get(exc.code, f"OpenAI returned HTTP {exc.code}. Check model access or try later.")) from None
    except (TimeoutError, socket.timeout):
        raise Problem("OpenAI timed out. Try again.") from None
    except urllib.error.URLError:
        raise Problem("Cannot connect to OpenAI. Check the network and try again.") from None
    except http.client.HTTPException:
        raise Problem("The OpenAI connection ended before the response was complete. Try again.") from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Problem("OpenAI returned an unreadable response.") from None


def rex_command(preset, ctx):
    if preset not in PRESETS or not re.fullmatch(r"client:[\w-]+", ctx.get("client") or ""):
        return None
    name, args = PRESETS[preset]
    catalog = ctx.get("actions", [])
    for action in catalog if isinstance(catalog, list) else ():
        if action.get("kind") != "client" or action.get("name") != name:
            continue
        schema = action.get("args") or {}
        # Only construct the public no-argument and enum signatures we understand.
        if set(schema.get("required", ())) - args.keys():
            continue
        if any(schema.get("properties", {}).get(k, {}).get("type") != "string" or
               v not in schema["properties"][k].get("enum", []) for k, v in args.items()):
            continue
        exe = ctx.get("rex_path") or shutil.which("rex") or (BUNDLE if sys.platform == "darwin" else None)
        if not exe or not os.path.isabs(exe) or not os.access(exe, os.X_OK):
            return None
        argv = [exe, "-C", ctx["client"], "do", name, *(f"{k}={v}" for k, v in args.items())]
        if sys.platform == "win32":
            return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
        return shlex.join(argv)
    return None


def search(ctx):
    query = ctx["query"].strip()
    if not line(query, 2000):
        raise Problem("Use a single-line question of up to 2,000 characters.")
    raw = openai(query, credentials.preferences().get("model") or ctx.get("model") or "gpt-4.1-mini",
                 ctx.get("keychain") is True, remote=ctx.get("remote") is True)
    if not isinstance(raw, dict) or not isinstance(raw.get("rows"), list):
        raise Problem("OpenAI returned an invalid suggestion list.")
    rows, seen = [], set()
    for item in raw["rows"][:3]:
        if not isinstance(item, dict):
            continue
        kind, cmd, summary = (item.get(k) for k in ("kind", "command", "summary"))
        if kind not in ("Rex", "Shell") or not line(cmd, 2048) or not line(summary, 300):
            continue
        if kind == "Rex":
            cmd = rex_command(cmd, ctx)
        elif cmd.startswith("```") or re.match(r"^(?:command\s+)?rex(?:\s|$)", cmd):
            continue
        if line(cmd, 2048) and cmd not in seen:
            rows.append({"kind": kind, "command": cmd, "summary": summary})
            seen.add(cmd)
    return {"rows": rows}


def exchange(block, request):
    if os.name != "posix":
        return ""
    if not isinstance(block, str) or not re.fullmatch(r"block:[a-zA-Z0-9-]{1,50}", block):
        return ""
    root = Path(f"/tmp/rex-ai-{os.geteuid()}")
    try:
        st = root.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700:
            return ""
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(0.5)
            sock.connect(str(root / block))
            sock.sendall((request + "\n").encode())
            with sock.makefile("rb") as reader:
                return reader.readline(120).decode("ascii").rstrip("\n")
    except (OSError, UnicodeError):
        return ""


def handle(mode, ctx):
    if mode == "check-desktop":
        if sys.platform == "darwin":
            credentials.broker("status")
        else:
            try:
                import tkinter as tk
                root = tk.Tk()
                root.withdraw()
                root.destroy()
            except (ImportError, RuntimeError) as exc:
                raise Problem("Local graphical Python with Tk is required for private key entry.") from exc
            except tk.TclError:
                raise Problem("No local desktop display for private key entry.") from None
            if sys.platform.startswith("linux") and not shutil.which("secret-tool"):
                raise Problem("Install secret-tool (libsecret tools) and use an unlocked Secret Service keyring.")
        return {"ok": True}
    if mode == "settings":
        prefs = credentials.preferences()
        return {"source": source(ctx.get("keychain"), prefs), "platform": sys.platform,
                "managed": prefs.get("credential") == "managed",
                "model": prefs.get("model") or ctx.get("model") or "gpt-4.1-mini"}
    if mode == "set-model":
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,119}", ctx.get("model", "")):
            raise Problem("Enter an OpenAI model ID, not a URL or API key.")
        if ctx["model"].startswith("sk-"):
            raise Problem("Do not paste API keys into the model field.")
        credentials.save_pref("model", ctx["model"])
        return {"ok": True}
    if mode == "test-key":
        src = source(ctx.get("keychain"), credentials.preferences())
        if src == "managed" and sys.platform == "darwin":
            credentials.broker("test")
        else:
            credentials.validate(key_for(src).encode("ascii"))
        return {"ok": True}
    if mode == "search":
        return search(ctx)
    if mode == "probe":
        token = exchange(ctx.get("block"), "probe")
        if re.fullmatch(r"[\d.]+", token):
            return {"token": token}
        if ctx.get("explain"):
            return {"reason": "zsh was busy when search opened" if token == "busy" else
                    "no local zsh hook answered when search opened"}
        return {}
    if mode == "stage" and line(ctx.get("command"), 2048) and re.fullmatch(r"[\d.]+", ctx.get("token", "")):
        reply = exchange(ctx.get("block"), ctx["token"] + " " + ctx["command"])
        return {"staged": reply == "staged"}
    return {"staged": False}


if __name__ == "__main__":
    try:
        result = handle(sys.argv[1], json.load(sys.stdin))
    except Problem as exc:
        result = {"error": str(exc)}
    except OSError:
        result = {"error": "Cannot access local settings or credentials."}
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        result = {"error": "Invalid command search request or response."}
    print(json.dumps(result))
