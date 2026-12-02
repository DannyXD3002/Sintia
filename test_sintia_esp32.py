import json
from pathlib import Path
from urllib.parse import parse_qs
import tempfile
import unittest
from unittest.mock import patch

from sintia_esp32 import (
    Esp32Controller,
    Esp32Device,
    Esp32Error,
    validate_esp32_token,
    validate_esp32_url,
    generate_esp32_token,
)

TOKEN = "sintia-local-token-0123456789-abcdef"


class Esp32ControllerTests(unittest.TestCase):
    def test_only_local_http_addresses_and_safe_tokens_are_accepted(self):
        self.assertEqual(
            validate_esp32_url("http://192.168.1.40:80/"),
            "http://192.168.1.40:80",
        )
        self.assertEqual(validate_esp32_url("http://esp32.local"), "http://esp32.local")
        with self.assertRaises(ValueError):
            validate_esp32_url("https://192.168.1.40")
        with self.assertRaises(ValueError):
            validate_esp32_url("http://device.example.com")
        with self.assertRaises(ValueError):
            validate_esp32_url("http://user:pass@192.168.1.40")
        self.assertEqual(validate_esp32_token(TOKEN), TOKEN)
        with self.assertRaises(ValueError):
            validate_esp32_token("short")
        with self.assertRaises(ValueError):
            validate_esp32_token("x" * 31 + "\r\nInjected: true")

    def test_generated_token_is_secure_format_and_unique(self):
        first = generate_esp32_token()
        second = generate_esp32_token()

        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 32)
        self.assertLessEqual(len(first), 128)
        self.assertEqual(validate_esp32_token(first), first)

    def test_discovery_accepts_only_known_outputs(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return json.dumps({
                    "devices": [
                        {"id": "riego1", "name": "Riego 1"},
                        {"id": "zone2", "name": "Zona 2"},
                        {"id": "light.sala", "name": "Sala"},
                        {"id": "riego2", "name": ""},
                    ]
                }).encode("utf-8")

        controller = Esp32Controller(Path("unused.json"))
        with patch("sintia_esp32._HTTP.open", return_value=FakeResponse()):
            devices = controller.discover_devices("http://192.168.1.40", TOKEN)

        self.assertEqual(
            devices,
            [Esp32Device("riego1", "Riego 1"), Esp32Device("zone2", "Zona 2")],
        )

    def test_config_persists_and_only_controls_selected_outputs(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return b'{"ok":true}'

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "esp32_lan.json"
            controller = Esp32Controller(config)
            controller.save_connection("http://192.168.1.40", TOKEN)
            controller.save_devices([Esp32Device("riego1", "Riego principal")])

            reloaded = Esp32Controller(config)
            self.assertEqual(reloaded.connection, ("http://192.168.1.40", TOKEN))
            self.assertEqual(reloaded.devices, (Esp32Device("riego1", "Riego principal"),))

            with patch("sintia_esp32._HTTP.open", return_value=FakeResponse()) as open_mock:
                reloaded.control_device("riego1", "turn_on")

            request = open_mock.call_args.args[0]
            self.assertEqual(request.get_method(), "POST")
            self.assertTrue(request.full_url.endswith("/api/sintia/control"))
            self.assertEqual(request.get_header("Authorization"), f"Bearer {TOKEN}")
            self.assertEqual(
                parse_qs(request.data.decode("ascii")),
                {"id": ["riego1"], "state": ["on"]},
            )

            with patch("sintia_esp32._HTTP.open") as open_mock:
                with self.assertRaises(Esp32Error):
                    reloaded.control_device("riego2", "turn_on")
                open_mock.assert_not_called()

            reloaded.disconnect()
            self.assertEqual(reloaded.connection, ("", ""))
            self.assertEqual(reloaded.devices, ())


if __name__ == "__main__":
    unittest.main()
