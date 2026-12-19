import io
import http.client
import json
import os
import shlex
import subprocess
import sys
import unittest
import urllib.error
from unittest.mock import patch

import helper


def row(kind, cmd, summary="Suggestion"):
    return dict(kind=kind, command=cmd, summary=summary)


def response(rows):
    content = [{"type": "output_text", "text": json.dumps({"rows": rows})}]
    return io.BytesIO(json.dumps({"status": "completed", "output": [
        {"type": "message", "content": content}]}).encode())


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.ctx = dict(query="What is listening on port 3000?", client="client:test",
                        rex_path=sys.executable, actions=[{"name": "private_internal_action", "kind": "lua"},
                        {"name": "pane.split", "kind": "client", "args": {"required": ["direction"],
                         "properties": {"direction": {"type": "string", "enum": ["right"]}}}}])
        key = patch.dict(os.environ, OPENAI_API_KEY="test-only")
        key.start()
        self.addCleanup(key.stop)
        for guard in (patch("credentials.preferences", return_value={}),
                      patch("credentials.broker", side_effect=AssertionError("Unexpected live broker call")),
                      patch("credentials.https_open", side_effect=AssertionError("Unexpected network call"))):
            guard.start()
            self.addCleanup(guard.stop)

    def test_public_request_and_both_result_kinds(self):
        shell = row("Shell", "lsof -nP -iTCP:3000 -sTCP:LISTEN")
        rex = row("Rex", "pane.split direction=right")
        with patch("credentials.https_open", return_value=response([shell, rex])) as send:
            rows = helper.search(self.ctx)["rows"]
        self.assertEqual(rows[0], shell)
        argv = [sys.executable, "-C", "client:test", "do", "pane.split", "direction=right"]
        if sys.platform == "win32":
            self.assertEqual(rows[1]["command"], "& " + " ".join("'" + a.replace("'", "''") + "'" for a in argv))
        else:
            self.assertEqual(shlex.split(rows[1]["command"]), argv)
        req = send.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.openai.com/v1/responses")
        body = json.loads(req.data)
        self.assertEqual(body["input"], self.ctx["query"])
        self.assertFalse(body["store"])
        for private in (b"private_internal_action", b"client:test", sys.executable.encode(), b"test-only"):
            self.assertNotIn(private, req.data)

    def test_unknown_unavailable_and_mismatched_signatures(self):
        for cmd in ("made.up", "private_internal_action", "pane.split direction=down",
                    "pane.split", "pane.zoom", "pane.split direction=right;uname"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(helper.rex_command(cmd, self.ctx))

    def test_no_arg_builtin_only_if_advertised(self):
        self.ctx["actions"] = [{"name": "client.settings", "kind": "client"}]
        self.assertIn("client.settings", helper.rex_command("client.settings", self.ctx))
        self.ctx["actions"][0]["kind"] = "lua"
        self.assertIsNone(helper.rex_command("client.settings", self.ctx))

    def test_unsafe_and_malformed_results(self):
        for cmd in ("echo ok\nwhoami", "pwd\r", "x\x00", "\x1b[32mfoo", "ls\u202e", "```sh"):
            with self.subTest(cmd=cmd), patch("helper.openai", return_value={"rows": [row("Shell", cmd)]}):
                self.assertEqual(helper.search(self.ctx)["rows"], [])
        with patch("helper.openai", return_value={"rows": "not a list"}):
            with self.assertRaisesRegex(helper.Problem, "invalid suggestion"):
                helper.search(self.ctx)

    def test_api_errors(self):
        with patch.dict(os.environ, OPENAI_API_KEY=""), self.assertRaisesRegex(helper.Problem, "OPENAI_API_KEY"):
            helper.search(self.ctx)
        for failure, msg in [(TimeoutError(), "timed out"), (http.client.IncompleteRead(b""), "response was complete"),
                             (urllib.error.HTTPError("url", 401, "", {}, io.BytesIO()), "rejected"),
                             (urllib.error.HTTPError("url", 429, "", {}, io.BytesIO()), "quota")]:
            with patch("credentials.https_open", side_effect=failure), self.assertRaisesRegex(helper.Problem, msg):
                helper.search(self.ctx)
        with patch("credentials.https_open", return_value=io.BytesIO(b"not JSON")), self.assertRaisesRegex(helper.Problem, "unreadable"):
            helper.search(self.ctx)

    def test_reject_before_socket_or_network(self):
        with patch("helper.exchange", side_effect=AssertionError):
            self.assertFalse(helper.handle("stage", {"command": "one\ntwo", "token": "1.2"})["staged"])
        with patch("helper.openai", side_effect=AssertionError):
            with self.assertRaises(helper.Problem):
                helper.search({"query": "x" * 2001})

    def test_keychain_is_opt_in(self):
        with patch.dict(os.environ, OPENAI_API_KEY=""), patch("helper.sys.platform", "darwin"), patch("helper.subprocess.run") as keychain:
            with self.assertRaisesRegex(helper.Problem, "OPENAI_API_KEY"):
                helper.search(self.ctx)
            keychain.assert_not_called()
            self.ctx["keychain"] = True
            keychain.return_value.stdout = b"fixture-key\n"
            with patch("credentials.https_open", return_value=response([])) as send:
                helper.search(self.ctx)
            self.assertEqual(send.call_args.args[0].get_header("Authorization"), "Bearer fixture-key")
            self.assertEqual(keychain.call_args.kwargs["timeout"], 12)
            for failure, message in [(subprocess.TimeoutExpired("security", 12), "choose Allow"),
                                     (subprocess.CalledProcessError(44, "security"), "not found"),
                                     (subprocess.CalledProcessError(51, "security"), "status 51")]:
                keychain.side_effect = failure
                with self.assertRaisesRegex(helper.Problem, message):
                    helper.search(self.ctx)


if __name__ == "__main__":
    unittest.main()
