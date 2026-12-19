import ctypes
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import credentials
import helper
import private_entry


class Settings(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "prefs.json"
        for p in (patch("credentials.preferences_path", return_value=self.path),
                  patch.dict(os.environ, OPENAI_API_KEY="")):
            p.start()
            self.addCleanup(p.stop)

    def test_model_survives_restart_and_no_key_in_file(self):
        helper.handle("set-model", {"model": "gpt-4.1"})
        self.assertEqual(helper.handle("settings", {})["model"], "gpt-4.1")
        with self.assertRaises(helper.Problem):
            helper.handle("set-model", {"model": "sk-test-secret"})
        self.assertEqual(json.loads(self.path.read_bytes()), {"model": "gpt-4.1"})

    def test_managed_mac_never_requests_plaintext_key(self):
        with patch("sys.platform", "darwin"), patch("credentials.broker") as broker:
            credentials.set_key("fixture-secret")
            broker.assert_called_once_with("set", b"fixture-secret", timeout=90)
            self.assertNotIn(b"fixture-secret", self.path.read_bytes())
            broker.return_value = {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "{\"rows\":[]}"}]}]}
            with patch("helper.key_for", side_effect=AssertionError):
                self.assertEqual(helper.search({"query": "find files"})["rows"], [])
            self.assertEqual(broker.call_args.args[0], "search")
            self.assertNotIn(b"fixture-secret", broker.call_args.args[1])
            helper.handle("test-key", {})
            broker.assert_called_with("test")
            credentials.remove_key()
            self.assertEqual(helper.handle("settings", {"keychain": True})["source"], "none")

    def test_managed_search_accepts_null_error_but_rejects_broker_failure(self):
        credentials.save_pref("credential", "managed")
        row = {"kind": "Shell", "command": "pwd", "summary": "Show the current directory"}
        completed = {"status": "completed", "error": None, "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps({"rows": [row]})}]}]}
        with patch("sys.platform", "darwin"), patch("credentials.subprocess.run") as run:
            run.return_value.stdout = json.dumps(completed).encode()
            self.assertEqual(helper.handle("search", {"query": "current directory"}), {"rows": [row]})
            run.return_value.stdout = b'{"error":"OpenAI returned HTTP 401."}'
            with self.assertRaisesRegex(credentials.Problem, "HTTP 401"):
                helper.handle("search", {"query": "current directory"})

    def test_linux_keeps_key_off_argv(self):
        with patch("sys.platform", "linux"), patch("credentials.validate"), patch("credentials.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b"test-secret\n"
            credentials.set_key("test-secret")
            self.assertEqual(run.call_args_list[0].kwargs["input"], b"test-secret")
            self.assertNotIn("test-secret", repr(run.call_args_list[0].args[0]))
            self.assertEqual(helper.handle("settings", {})["source"], "managed")
            credentials.remove_key()
            self.assertIn("clear", run.call_args.args[0])

    def test_windows_native_api_contract(self):
        dll = MagicMock()
        with patch.object(ctypes, "WinDLL", create=True, return_value=dll):
            seen = []
            def write(ptr, flags):
                record = ptr._obj
                seen.append((record.TargetName, record.Persist, ctypes.string_at(record.CredentialBlob,
                                                                                record.CredentialBlobSize)))
                return 1
            dll.CredWriteW.side_effect = write
            credentials.windows("set", b"fixture")
            self.assertEqual(seen, [(credentials.SERVICE, 2, b"fixture")])
            credentials.windows("remove")
            dll.CredDeleteW.assert_called_once_with(credentials.SERVICE, 1, 0)

    def test_rejected_key_preserves_previous_preferences(self):
        with patch("sys.platform", "linux"), patch("credentials.validate", side_effect=credentials.Problem("401")), \
             patch("credentials.vault", side_effect=AssertionError):
            with self.assertRaisesRegex(credentials.Problem, "401"):
                credentials.set_key("invalid")
        self.assertFalse(self.path.exists())

    def test_cancelled_desktop_dialog_cannot_mutate_store(self):
        with patch("private_entry.subprocess.run", return_value=subprocess.CompletedProcess([], 1, b"", b"")), \
             patch("credentials.remove_key", side_effect=AssertionError), patch("credentials.set_key", side_effect=AssertionError), \
             patch("credentials.broker", side_effect=AssertionError):
            for mode in ("set", "import-legacy", "remove"):
                private_entry.darwin_dialog(mode)

    def test_windows_preview_and_environment_precedence(self):
        with patch("os.name", "nt"):
            self.assertEqual(helper.handle("probe", {"block": "block:1"}), {})
        credentials.save_pref("credential", "managed")
        with patch.dict(os.environ, OPENAI_API_KEY="env-fixture"):
            self.assertEqual(helper.handle("settings", {})["source"], "environment")
