"""Run against a temporary Rex server; does not load or edit personal Rex config."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
REX = shutil.which("rex") or "/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"


def until(fn):
    end = time.monotonic() + 4
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(.05)
    raise AssertionError("Timed out waiting for " + repr(fn))


def mock_palette(d, command, routed=False):
    python = d / "mock-openai"
    python.write_text(f"""#!{sys.executable}
import json, os, runpy, sys
from io import BytesIO
from unittest.mock import patch
rows = [dict(kind="Shell", command={command!r}, summary="Create the test marker")]
message = dict(type="message", content=[dict(type="output_text", text=json.dumps(dict(rows=rows)))])
response = BytesIO(json.dumps(dict(status="completed", output=[message])).encode())
os.environ["OPENAI_API_KEY"] = "offline-test-only"
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
with patch("credentials.https_open", return_value=response):
    runpy.run_path(sys.argv[0], run_name="__main__")
""")
    python.chmod(0o700)
    script = d / "picker-test.lua"
    script.write_text(f"""
local register = rex.action
rex.action = function(a)
  local original = a.run
  a.run = function(ctx)
    ctx.client_id = "client:fixture"
    {('ctx.server = "remote-test"' if routed else '')}
    rex.client.inspect = function()
      return {{client = {{session_ids = {{ctx.session_id}}}}, actions = {{}}}}
    end
    rex.ui.input = function(p) assert(p.confirm == "Search with OpenAI"); return "Create test marker" end
    rex.ui.pick = function(p)
      assert(p.title == {json.dumps("Paste into remote pane (no Return)" if routed else "Review a command")} and p.items[1].title == {json.dumps(command)}, p.title)
      return p.items[1].id
    end
    return original(ctx)
  end
  register(a)
end
require("plugins.rex-ai-commands").setup{{dir={json.dumps(str(ROOT))}, python={json.dumps(str(python))}}}
""")
    return str(script)


def settings_probe(d):
    fixture = d / "settings-fixture"
    fixture.mkdir()
    for name in ("helper.py", "credentials.py", "mac-actions.txt"):
        (fixture / name).symlink_to(ROOT / name)
    (fixture / "private_entry.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        f"Path({str(d / 'private-launched')!r}).write_text(sys.argv[1])\n")
    cfg = d / "settings-test.lua"
    cfg.write_text(f"""
local register = rex.action
rex.action = function(a)
  if a.name == "ai_command_settings" then
    local original = a.run
    a.run = function(ctx)
      rex.ui.pick = function(p)
        assert(p.title:find("Settings") and p.items[1].id == "import-legacy")
        return "import-legacy"
      end
      return original(ctx)
    end
  end
  register(a)
end
require("plugins.rex-ai-commands").setup{{dir={json.dumps(str(fixture))}, keychain=true, python={json.dumps(sys.executable)}}}
""")
    return str(cfg)


def smoke(d):
    (d / "plugins").mkdir()
    (d / "plugins/rex-ai-commands").symlink_to(ROOT, target_is_directory=True)
    config = d / "init.lua"
    config.write_text('require("plugins.rex-ai-commands").setup()\n')
    (d / ".zshrc").write_text(f"PS1='test> '\nsource {shlex.quote(str(ROOT / 'stage.zsh'))}\n")
    endpoint = "unix://" + str(d / "server.sock")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("REX_", "OPENAI_"))}
    env["XDG_CONFIG_HOME"] = str(d / "xdg")
    with subprocess.Popen([REX, "server", "run", "--listen", endpoint, "--config", str(config),
                           "--restore=false", "--state-dir", str(d / "state")], env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        def run(*args):
            return subprocess.check_output([REX, "--autostart=false", "-S", endpoint, *args],
                                           env=env, timeout=5, text=True)

        def helper(mode, **kw):
            return json.loads(subprocess.check_output([sys.executable, str(ROOT / "helper.py"), mode],
                              input=json.dumps({"block": block, **kw}), env=env, timeout=3, text=True))

        try:
            until((d / "server.sock").is_socket)
            keymap = json.loads(run("keymap", "--json"))
            assert keymap["config"]["path"] == str(config)
            assert any(b["action"] == "ai_command_search" and b["keys"] == ["shift+cmd+j"]
                       for b in keymap["bindings"]), keymap["bindings"]
            print("Rex resolved ⌘⇧J to ai_command_search")
            session = json.loads(run("new", "ai-search-smoke", "--shell=none", "--env", "ZDOTDIR="+str(d),
                                     "--json", "--", "/bin/zsh", "-d", "-i"))
            block = session["initial_windows"][0]["block_ids"][0]
            sid = session["session_id"]
            target = ("-s", sid, "-b", block)
            if sys.platform == "darwin" and (ROOT / "bin/rex-ai-openai").is_file():
                run("do", *target, settings_probe(d), "--action", "ai_command_settings")
                until((d / "private-launched").is_file)
                assert (d / "private-launched").read_text() == "import-legacy"
                print("Rex settings action launched a detached local dialog fixture without requesting a key")
            def capture():
                return run("capture", *target, "--trim")
            token = until(lambda: helper("probe"))
            marker = d / "manual-return"
            cmd = f"printf reviewed > {shlex.quote(str(marker))}"
            run("do", *target, mock_palette(d, cmd), "--action", "ai_command_search")
            assert not marker.exists()
            assert "printf reviewed" in capture()
            assert not helper("stage", command="pwd", **token)["staged"]
            run("send-key", *target, "enter")
            until(marker.is_file)
            assert marker.read_text() == "reviewed"
            remote_marker = d / "paste-return"
            remote_cmd = f"printf pasted > {shlex.quote(str(remote_marker))}"
            run("do", *target, mock_palette(d, remote_cmd, routed=True), "--action", "ai_command_search")
            until(lambda: "printf pasted" in capture())
            assert not remote_marker.exists()
            run("send-key", *target, "enter")
            until(remote_marker.is_file)
            assert remote_marker.read_text() == "pasted"
            print("Routed branch: a single Rex paste inserted text; only separate Return executed it")
            until(lambda: helper("probe"))
            assert not helper("stage", command="echo stale", **token)["staged"]
            token = helper("probe")
            run("send", *target, "echo existing-input")
            until(lambda: "existing-input" in capture())
            assert "busy" in helper("probe", explain=True)["reason"]
            assert not helper("stage", command="echo wrong", **token)["staged"]
            assert "existing-input" in capture()
            run("send-key", *target, "ctrl+c")
            token = until(lambda: helper("probe"))
            run("send", *target, "--submit", "/bin/cat")
            until(lambda: not helper("probe"))
            assert "no local zsh hook" in helper("probe", explain=True)["reason"]
            assert not helper("stage", command="echo wrong", **token)["staged"]
            assert "echo wrong" not in capture()
            run("send-key", *target, "ctrl+c")
            until(lambda: helper("probe"))
            run("send", *target, "--submit", "exit")
            print("Real zsh: staged without execution; manual Return ran it; existing input, stale prompt and running job protected")
        finally:
            server.terminate()
            server.wait(timeout=5)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="rex-ai-test-") as tmp:
        smoke(Path(tmp))
