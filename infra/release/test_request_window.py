"""Exercise the platform admission protocol without network or deployment access."""

import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "window", Path(__file__).with_name("request-window.py")
)
window = importlib.util.module_from_spec(spec)
spec.loader.exec_module(window)


class AdmissionTests(unittest.TestCase):
    def test_locations(self):
        raw = "".join(
            f"    location {path} {{\n    }}\n"
            for path in ("/", "/api/", "/p/", "/llm/")
        )
        result = window.render(raw)
        self.assertEqual(result.count("auth_request /_yleum_wait_"), 3)
        self.assertEqual(result.count("proxy_pass_request_headers off;"), 2)
        self.assertIn("    location /llm/ {\n    }", result)
        with self.assertRaises(ValueError):
            window.render(result)
        with self.assertRaises(ValueError):
            window.render(raw.replace("/api/", "/missing/"))

    def test_release_arms_both_windows(self):
        text = Path(__file__).with_name("deploy-prod.sh").read_text()
        for service, command in (
            ("web", "--no-deps web"),
            ("api", "--force-recreate api worker generation-worker"),
        ):
            marker = "open_request_window " + service + "\n"
            self.assertEqual(text.count(marker), 1)
            self.assertIn(command, text.split(marker)[1].splitlines()[0])
        self.assertIn("yleum-cutover-web/compose-done", text)


@unittest.skipUnless(hasattr(asyncio, "start_unix_server"), "Linux Unix sockets")
class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, same):
        target = "a" * 40
        started = asyncio.Event()
        current = [target if same else "b" * 40]
        running = ["old"]
        with (
            tempfile.TemporaryDirectory() as name,
            patch.object(window.os, "chown"),
            patch.object(window, "notify", started.set),
            patch.object(window, "revision", lambda service: current[0]),
            patch.object(window, "container", lambda service: running[0]),
        ):
            root = Path(name)
            task = asyncio.create_task(window.serve("api", target, root))
            await asyncio.wait_for(started.wait(), 3)
            self.assertTrue((root / "hold").is_file())
            reader, writer = await asyncio.open_unix_connection(str(root / "wait.sock"))
            writer.write(b"GET /admit HTTP/1.1\r\nHost: localhost\r\n\r\n")
            await writer.drain()
            response = asyncio.create_task(reader.read())
            await asyncio.sleep(0.31)
            self.assertFalse(response.done())
            current[0] = target
            running[0] = "new"
            self.assertTrue(
                (await asyncio.wait_for(response, 2)).startswith(b"HTTP/1.1 204")
            )
            await task
            writer.close()
            await writer.wait_closed()
            self.assertFalse((root / "hold").exists())

    async def test_health_required(self):
        await self.exercise(False)

    async def test_same_revision_waits_for_new_container(self):
        await self.exercise(True)
