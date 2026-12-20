"""Exercise the actual production location and method map on a loopback-only nginx."""
import http.server
import json
import runpy
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path


class Echo(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps([self.command, self.path, data.decode()]).encode())

    do_PATCH = do_POST = do_DELETE = do_PUT = do_GET

    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which("nginx"), "requires nginx")
class SaveDuringRelease(unittest.TestCase):
    def test_scoped_rewrite(self):
        gate = runpy.run_path(str(Path(__file__).with_name("generation-ingress-drain.py")))
        with tempfile.TemporaryDirectory() as root, http.server.HTTPServer(("127.0.0.1", 0), Echo) as upstream:
            threading.Thread(target=upstream.serve_forever, daemon=True).start()
            self.addCleanup(upstream.shutdown)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            vhost = f"""server {{
                listen 127.0.0.1:{port};
                location /api/ {{ proxy_pass http://127.0.0.1:{upstream.server_port}; }}
            }}"""
            conf = Path(root) / "nginx.conf"
            conf.write_bytes(
                b"pid nginx.pid; error_log stderr; events {} http { access_log off; "
                + gate["MAP_BODY"] + gate["render_vhost"](vhost.encode()) + b"}"
            )
            proc = subprocess.Popen(["nginx", "-p", root, "-c", str(conf), "-g", "daemon off;"])
            try:
                for _ in range(100):
                    if proc.poll() is not None:
                        self.fail("nginx exited")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=1):
                            break
                    except OSError:
                        time.sleep(0.02)
                base = "/api/projects/00000000-0000-0000-0000-000000000000/"
                for method, suffix, target in [
                    ("PUT", "max/config", "max/release-config"),
                    ("PATCH", "max/content", "max/release-content"),
                    ("PATCH", "max/config/url-attached", "max/config/url-attached"),
                    ("POST", "max/content-image", "max/content-image"),
                    ("GET", "max/config", "max/config"),
                    ("POST", "generation/cancel", "generation/cancel"),
                    ("POST", "restorations/x/cancel", "restorations/x/cancel"),
                    ("POST", "prompt", None), ("POST", "max/preview-session", None),
                    ("POST", "max/sync-kit", None), ("POST", "deploy", None),
                    ("PUT", "max/config/extra", None), ("PATCH", "max/release-content", None),
                    ("DELETE", "max/content", None), ("PATCH", "max/config", None),
                    ("PUT", "max/content", None), ("DELETE", "", None),
                ]:
                    with self.subTest(method=method, path=suffix):
                        url = f"http://127.0.0.1:{port}{base}{suffix}?x=7"
                        req = urllib.request.Request(url, method=method, data=b'{"version":4}')
                        if target is None:
                            with self.assertRaises(urllib.error.HTTPError) as caught:
                                urllib.request.urlopen(req, timeout=3).close()
                            self.assertTrue(gate["is_drain_response"](caught.exception))
                        else:
                            with urllib.request.urlopen(req, timeout=3) as reply:
                                self.assertEqual(json.load(reply), [method, base + target + "?x=7", '{"version":4}'])
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
