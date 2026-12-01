import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from setup_download import EVENT_PREFIX, download


class DownloadProgressTests(unittest.TestCase):
    def test_resumes_partial_download_and_reports_byte_progress(self):
        content = b"model-data-" * 30000

        class Handler(BaseHTTPRequestHandler):
            data = content

            def do_GET(self):
                requested_range = self.headers.get("Range")
                offset = int(requested_range.removeprefix("bytes=").removesuffix("-")) if requested_range else 0
                body = self.data[offset:]
                self.send_response(206 if offset else 200)
                self.send_header("Content-Length", str(len(body)))
                if offset:
                    self.send_header("Content-Range", f"bytes {offset}-{len(self.data) - 1}/{len(self.data)}")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "model.bin"
                partial = target.with_name(target.name + ".part")
                partial.write_bytes(content[:1000])
                with patch("builtins.print") as print_mock:
                    download(f"http://127.0.0.1:{server.server_port}/model", target)

                self.assertEqual(target.read_bytes(), content)
                self.assertFalse(partial.exists())
                messages = [call.args[0] for call in print_mock.call_args_list]
                events = [
                    json.loads(message[len(EVENT_PREFIX) :])
                    for message in messages
                    if message.startswith(EVENT_PREFIX)
                ]
                self.assertTrue(events)
                self.assertEqual(events[0]["downloaded"], 1000)
                self.assertEqual(events[-1]["downloaded"], len(content))
                self.assertEqual(events[-1]["total"], len(content))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
