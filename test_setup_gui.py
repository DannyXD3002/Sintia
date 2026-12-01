import tkinter as tk
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from setup_gui import (
    SetupWindow,
    cleanup_downloaded_content,
    format_megabytes,
    parse_event,
    whisper_gpu_setup_requested,
)


class SetupGuiHelperTests(unittest.TestCase):
    def test_format_megabytes_displays_unknown_and_known_sizes(self):
        self.assertEqual(format_megabytes(None), "—")
        self.assertEqual(format_megabytes(1024 * 1024), "1.0 MB")

    def test_progress_events_are_parsed_without_accepting_other_output(self):
        self.assertIsNone(parse_event("ordinary installer output"))
        event = parse_event('SINTIA_GUI_EVENT:{"type":"stage","message":"Descargando"}')
        self.assertEqual(event, {"type": "stage", "message": "Descargando"})

    def test_gpu_setup_confirmation_is_only_requested_for_whisper_models(self):
        self.assertTrue(whisper_gpu_setup_requested(["--pc"]))
        self.assertTrue(whisper_gpu_setup_requested(["--model", "tiny"]))
        self.assertFalse(whisper_gpu_setup_requested(["--model", "vosk"]))
        self.assertFalse(whisper_gpu_setup_requested(["--regenerate", "base"]))
        self.assertFalse(whisper_gpu_setup_requested([]))

    def test_setup_window_builds_without_starting_the_installer(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display is unavailable: {error}")
        try:
            with patch.object(SetupWindow, "_start", lambda _self: None):
                SetupWindow(root, Path(__file__).resolve().parent, "windows", [])
                root.update()
                self.assertEqual(root.title(), "Instalación de Sintia")
                self.assertTrue(root.winfo_viewable())
        finally:
            root.destroy()

    def test_cleanup_removes_only_download_assets_and_keeps_user_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            whisper = root / "models" / "whisper"
            whisper.mkdir(parents=True)
            (whisper / "model.bin").write_bytes(b"model")
            vosk = root / "vosk-model-small-es-0.42"
            vosk.mkdir()
            (vosk / "data.bin").write_bytes(b"vosk")
            config = root / "config" / "env"
            config.parent.mkdir()
            config.write_text("ANTHROPIC_API_KEY=private\n", encoding="utf-8")

            removed = cleanup_downloaded_content(root)

            self.assertIn(str(Path("models") / "whisper"), removed)
            self.assertFalse(whisper.exists())
            self.assertFalse(vosk.exists())
            self.assertTrue(config.is_file())


if __name__ == "__main__":
    unittest.main()
