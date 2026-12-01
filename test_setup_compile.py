import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from setup_compile import (
    INSTALL_MARKER,
    _install_bundle,
    build_and_install,
    collect_data_files,
    pyinstaller_command,
    resolve_whisper_model,
)


class SetupCompileTests(unittest.TestCase):
    def test_collects_models_and_voice_for_packaging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vosk = root / "vosk-model-small-es-0.42" / "am"
            vosk.mkdir(parents=True)
            (vosk / "final.mdl").write_bytes(b"vosk")
            voices = root / "voices"
            voices.mkdir()
            (voices / "voice.onnx").write_bytes(b"voice")
            (voices / "voice.onnx.json").write_text("{}", encoding="utf-8")
            whisper = root / "ggml-test.bin"
            whisper.write_bytes(b"whisper")

            data_files = collect_data_files(root, whisper)

            destinations = {destination for _, destination in data_files}
            self.assertIn("vosk-model-small-es-0.42", destinations)
            self.assertIn("voices", destinations)
            self.assertIn("models/whisper/ggml-test.bin", destinations)

    def test_rejects_missing_vosk_model_before_building(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                collect_data_files(Path(directory), None)

    def test_refuses_cross_platform_compilation(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("setup_compile.detect_platform", return_value=("windows", "Windows")):
                with self.assertRaisesRegex(RuntimeError, "no se puede compilar linux"):
                    build_and_install(Path(directory), requested_platform="linux")

    def test_reads_relative_whisper_path_from_user_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env_file = root / "AppData" / "Sintia" / "env"
            env_file.parent.mkdir(parents=True)
            env_file.write_text('SINTIA_WHISPER_MODEL="models/ggml-test.bin"\n', encoding="utf-8")
            model = root / "models" / "ggml-test.bin"
            model.parent.mkdir()
            model.write_bytes(b"model")
            with patch.dict(os.environ, {"APPDATA": str(root / "AppData")}, clear=True):
                resolved = resolve_whisper_model(root, "windows")
            self.assertEqual(resolved, model.resolve())

    def test_refuses_unmanaged_install_and_replaces_marked_install(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "installed"
            target.mkdir()
            (target / "user-file.txt").write_text("keep", encoding="utf-8")
            bundle = root / "stage" / "Sintia"
            bundle.mkdir(parents=True)
            (bundle / "Sintia.exe").write_bytes(b"new")

            with self.assertRaises(FileExistsError):
                _install_bundle(bundle, target, {"managed_by": "Sintia"})
            self.assertTrue((target / "user-file.txt").is_file())

            (target / INSTALL_MARKER).write_text(
                json.dumps({"managed_by": "Sintia"}), encoding="utf-8"
            )
            _install_bundle(bundle, target, {"managed_by": "Sintia"})

            self.assertTrue((target / "Sintia.exe").is_file())
            self.assertFalse((target / "user-file.txt").exists())

    def test_pyinstaller_command_bundles_data_and_selects_platform_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = [(root / "model", "models/whisper/model")]

            command = pyinstaller_command(root, root / "dist", root / "work", "windows", files)

            self.assertIn("--onedir", command)
            self.assertIn("--windowed", command)
            self.assertIn(f"{files[0][0]};models/whisper/model", command)
            self.assertEqual(command[-1], str(root / "sintia.py"))


if __name__ == "__main__":
    unittest.main()
