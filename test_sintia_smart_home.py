import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sintia_smart_home import (
    HomeAssistantController,
    HomeAssistantError,
    LightDevice,
    parse_light_command,
    validate_home_assistant_url,
)


class HomeAssistantSettingsTests(unittest.TestCase):
    def test_local_http_and_remote_https_are_supported(self):
        self.assertEqual(
            validate_home_assistant_url("http://192.168.1.20:8123/"),
            "http://192.168.1.20:8123",
        )
        self.assertEqual(
            validate_home_assistant_url("https://home.example.com"),
            "https://home.example.com",
        )
        with self.assertRaises(ValueError):
            validate_home_assistant_url("http://home.example.com")
        with self.assertRaises(ValueError):
            validate_home_assistant_url("http://user:password@homeassistant.local")

    def test_light_intents_choose_names_and_ask_when_ambiguous(self):
        devices = (
            LightDevice("light.sala", "Sala"),
            LightDevice("light.cocina", "Cocina"),
        )

        command = parse_light_command("Prende la lámpara de la cocina", devices)
        self.assertEqual(command.action, "turn_on")
        self.assertEqual(command.device.entity_id, "light.cocina")

        command = parse_light_command("apaga la luz", devices)
        self.assertIsNone(command.device)
        self.assertIn("Sala", command.response)
        self.assertIn("Cocina", command.response)

    def test_light_intent_explains_when_no_devices_are_configured(self):
        command = parse_light_command("enciende la luz", ())
        self.assertIn("Ajustes", command.response)
        self.assertIsNone(parse_light_command("activa el modo de lectura", ()))

    def test_tokens_reject_header_injection_and_non_ascii(self):
        controller = HomeAssistantController(Path("unused.json"))
        with self.assertRaises(ValueError):
            controller.save_connection("http://homeassistant.local", "token\r\nInjected: true")
        with self.assertRaises(ValueError):
            controller.save_connection("http://homeassistant.local", "tóken")

    def test_config_persists_and_only_controls_configured_lights(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "home_assistant.json"
            controller = HomeAssistantController(config_path)
            controller.save_connection("http://homeassistant.local:8123", "local-token")
            controller.save_lights([LightDevice("light.sala", "Sala")])

            reloaded = HomeAssistantController(config_path)
            self.assertEqual(reloaded.connection, ("http://homeassistant.local:8123", "local-token"))
            self.assertEqual(reloaded.devices, (LightDevice("light.sala", "Sala"),))

            with patch("sintia_smart_home._open_url", return_value=FakeResponse()) as urlopen_mock:
                reloaded.control_light("light.sala", "turn_on")

            request = urlopen_mock.call_args.args[0]
            self.assertEqual(request.get_method(), "POST")
            self.assertTrue(request.full_url.endswith("/api/services/light/turn_on"))
            self.assertEqual(request.get_header("Authorization"), "Bearer local-token")
            self.assertEqual(json.loads(request.data), {"entity_id": "light.sala"})

            with patch("sintia_smart_home._open_url") as urlopen_mock:
                with self.assertRaises(HomeAssistantError):
                    reloaded.control_light("light.otra", "turn_on")
                urlopen_mock.assert_not_called()

            reloaded.disconnect()
            self.assertEqual(reloaded.connection, ("", ""))
            self.assertEqual(reloaded.devices, ())

    def test_discovery_lists_only_valid_lights(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return json.dumps([
                    {
                        "entity_id": "light.cocina",
                        "attributes": {"friendly_name": "Cocina"},
                    },
                    {
                        "entity_id": "switch.ventilador",
                        "attributes": {"friendly_name": "Ventilador"},
                    },
                    {
                        "entity_id": "light.sala",
                        "attributes": {"friendly_name": "Sala"},
                    },
                ]).encode("utf-8")

        controller = HomeAssistantController(Path("unused.json"))
        with patch("sintia_smart_home._open_url", return_value=FakeResponse()):
            devices = controller.discover_lights(
                "http://homeassistant.local:8123",
                "local-token",
            )
        self.assertEqual(
            devices,
            [LightDevice("light.cocina", "Cocina"), LightDevice("light.sala", "Sala")],
        )


if __name__ == "__main__":
    unittest.main()
