"""Exercise deployment handoff without Docker, systemd or a live database."""

import importlib.util
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

spec = importlib.util.spec_from_file_location(
    "warm", Path(__file__).with_name("warm-release.py")
)
warm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(warm)
REV = "a" * 40


retire_owned = warm.retire


class Handoff(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, RUNTIME_DIRECTORY=str(self.root)))
        stack.enter_context(patch.object(warm, "ROOT", self.root))
        stack.enter_context(patch.object(warm.time, "sleep"))
        self.owner = str(uuid4())
        for name in (
            "probe",
            "command",
            "launch",
            "ready",
            "notify",
            "retire",
            "verify_fence",
        ):
            setattr(self, name, stack.enter_context(patch.object(warm, name)))
        self.command.side_effect = lambda *args: REV if "rev-parse" in args else ""
        self.probe.return_value = "b" * 40
        self.ready.return_value = True
        self.active = self.root / "active"
        self.done = self.root / "complete"

    def run_pair(self):
        warm.supervise(REV, self.owner)

    def signal(self):
        self.assertTrue(self.active.is_file())
        self.assertEqual(self.launch.call_count, 2)
        (self.root / "swapped").touch()

    def test_exact_handoff_and_retirement(self):
        self.notify.side_effect = self.signal
        self.retire.side_effect = lambda *_: self.assertFalse(self.active.exists())
        self.run_pair()
        self.assertTrue(self.done.exists())
        self.assertFalse(self.active.exists())
        self.assertEqual(
            [x.args[0] for x in self.retire.call_args_list], ["web", "api"]
        )
        self.assertEqual(self.ready.call_args_list[-1].args, (REV, False))
        self.assertEqual(self.verify_fence.call_count, 3)

    def test_schema_change_fails_before_routing(self):
        self.command.side_effect = [REV, "apps/api/migrations/versions/1.py"]
        with self.assertRaisesRegex(RuntimeError, "schema"):
            self.run_pair()
        self.launch.assert_not_called()
        self.notify.assert_not_called()

    def test_incomplete_pair_is_never_used(self):
        self.launch.side_effect = ["api", RuntimeError("no web")]
        with self.assertRaisesRegex(RuntimeError, "no web"):
            self.run_pair()
        self.notify.assert_not_called()
        self.assertFalse(self.active.exists())
        self.assertEqual(self.retire.call_count, 2)

    def test_recheck_before_replacement(self):
        self.ready.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, "lost standby"):
            self.run_pair()
        self.notify.assert_not_called()
        self.assertFalse(self.active.exists())
        self.assertFalse(self.done.exists())

    def test_lost_fence_aborts_before_swap(self):
        self.verify_fence.side_effect = [None, RuntimeError("changed")]
        with self.assertRaisesRegex(RuntimeError, "changed"):
            self.run_pair()
        self.notify.assert_not_called()
        self.assertFalse(self.active.exists())

    def test_foreign_instance_is_never_stopped(self):
        self.command.side_effect = [
            "c" * 64,
            json.dumps([{"Name": "/wrong", "Config": {"Labels": {}}}]),
        ]
        with self.assertRaisesRegex(RuntimeError, "identity"):
            retire_owned("api", "mine")
        self.assertEqual(self.command.call_count, 2)

    def test_wrong_owner_does_not_close_window(self):
        (self.root / "owner").write_text(json.dumps([REV, self.owner, "mine"]))
        self.active.touch()
        with self.assertRaisesRegex(RuntimeError, "wrong window"):
            warm.finish(REV, str(uuid4()))
        self.assertFalse((self.root / "swapped").exists())

    def test_delayed_primary_keeps_serving_until_recovery(self):
        self.notify.side_effect = self.signal

        def attempts(target, warm_pair):
            if warm_pair:
                return True
            self.assertTrue(self.active.exists())
            return self.ready.call_count > 4

        self.ready.side_effect = attempts
        self.run_pair()
        self.assertTrue(self.done.exists())
        self.assertGreaterEqual(self.ready.call_count, 5)

    def test_failed_release_waits_on_verified_pair_and_never_issues_receipt(self):
        self.notify.side_effect = self.signal
        self.ready.side_effect = [True, True, RuntimeError("startup"), False, True]
        self.probe.side_effect = ["b" * 40, None]
        with self.assertRaisesRegex(RuntimeError, "startup"):
            self.run_pair()
        self.assertEqual(self.ready.call_count, 5)
        self.assertFalse(self.active.exists())
        self.assertFalse(self.done.exists())

    def test_retirement_failure_is_not_success(self):
        self.notify.side_effect = self.signal
        self.retire.side_effect = [RuntimeError("late"), None]
        with self.assertRaisesRegex(RuntimeError, "late"):
            self.run_pair()
        self.assertEqual(self.retire.call_count, 2)
        self.assertFalse(self.done.exists())

    def test_routes_are_fixed_not_header_controlled(self):
        rule = "proxy_pass         http://127.0.0.1:"
        src = "".join(rule + str(port) + ";\n" for port in (3100, 8200, 8200, 9100))
        out = warm.render(src)
        self.assertEqual(out.count(warm.route("api")), 2)
        self.assertIn(rule + "9100;", out)
        self.assertNotIn("$http", out)
        with self.assertRaisesRegex(RuntimeError, "layout"):
            warm.render(out)

    def test_release_sequence(self):
        body = Path(__file__).with_name("deploy-prod.sh").read_text()
        self.assertIn(
            'git -C "$REPO" diff --quiet "$API_RUNTIME_SHA" "$SHA" -- apps/api/migrations',
            body,
        )
        self.assertLess(
            body.index('reader_control core install --release "$SHA"'),
            body.index("open_request_window api\n"),
        )
        self.assertLess(
            body.index("--no-deps web"), body.index("\n  finish_request_window\n")
        )
        self.assertLess(
            body.index("\n  finish_request_window\n"), body.rindex("публичный health")
        )
