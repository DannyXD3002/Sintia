import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sintia_gpu_setup


class GpuSetupTests(unittest.TestCase):
    def test_gpu_setup_is_automatic_without_an_explicit_no(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(sintia_gpu_setup._confirm_install())

    def test_no_detected_gpu_skips_confirmation_and_build(self):
        with (
            patch.object(sintia_gpu_setup.platform, "system", return_value="Linux"),
            patch.object(sintia_gpu_setup, "gpu_inventory", return_value=[]),
            patch.object(sintia_gpu_setup, "_confirm_install") as confirm,
            patch.object(sintia_gpu_setup, "_build_and_install_vulkan") as build,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = sintia_gpu_setup.prepare_gpu(Path("unused-env"))

        self.assertEqual(result, 0)
        confirm.assert_not_called()
        build.assert_not_called()

    def test_existing_gpu_backend_enables_auto_only_when_not_configured(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "env"
            env_file.write_text("ANTHROPIC_API_KEY=private\n", encoding="utf-8")
            with (
                patch.object(sintia_gpu_setup.platform, "system", return_value="Linux"),
                patch.object(sintia_gpu_setup, "gpu_inventory", return_value=["Intel GPU"]),
                patch.object(sintia_gpu_setup, "_installed_gpu_backends", return_value=["VULKAN"]),
                patch.object(sintia_gpu_setup, "_confirm_install") as confirm,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                sintia_gpu_setup.prepare_gpu(env_file)

            content = env_file.read_text(encoding="utf-8")
            self.assertIn("ANTHROPIC_API_KEY=private", content)
            self.assertIn('SINTIA_ASR_USE_GPU="auto"', content)
            confirm.assert_not_called()

    def test_existing_backend_replaces_cpu_setting_with_auto(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "env"
            env_file.write_text('SINTIA_ASR_USE_GPU="0"\n', encoding="utf-8")
            with (
                patch.object(sintia_gpu_setup.platform, "system", return_value="Linux"),
                patch.object(sintia_gpu_setup, "gpu_inventory", return_value=["Intel GPU"]),
                patch.object(sintia_gpu_setup, "_installed_gpu_backends", return_value=["VULKAN"]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                sintia_gpu_setup.prepare_gpu(env_file)

            self.assertIn('SINTIA_ASR_USE_GPU="auto"', env_file.read_text(encoding="utf-8"))

    def test_declining_optional_gpu_install_keeps_cpu_available(self):
        with (
            patch.object(sintia_gpu_setup.platform, "system", return_value="Windows"),
            patch.object(sintia_gpu_setup, "gpu_inventory", return_value=["Intel GPU"]),
            patch.object(sintia_gpu_setup, "_installed_gpu_backends", return_value=[]),
            patch.object(sintia_gpu_setup, "_confirm_install", return_value=False),
            patch.object(sintia_gpu_setup, "_ensure_windows_toolchain") as toolchain,
            patch.object(sintia_gpu_setup, "_build_and_install_vulkan") as build,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = sintia_gpu_setup.prepare_gpu(Path("unused-env"))

        self.assertEqual(result, 0)
        toolchain.assert_not_called()
        build.assert_not_called()

    def test_accepted_gpu_setup_builds_vulkan_and_selects_auto(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "env"
            with (
                patch.object(sintia_gpu_setup.platform, "system", return_value="Windows"),
                patch.object(sintia_gpu_setup, "gpu_inventory", return_value=["Intel GPU"]),
                patch.object(sintia_gpu_setup, "_installed_gpu_backends", return_value=[]),
                patch.object(sintia_gpu_setup, "_confirm_install", return_value=True),
                patch.object(
                    sintia_gpu_setup,
                    "_ensure_windows_toolchain",
                    return_value=(Path("VsDevCmd.bat"), Path("VulkanSDK"), "git"),
                ),
                patch.object(sintia_gpu_setup, "_build_and_install_vulkan") as build,
                patch.object(sintia_gpu_setup, "_module_directory", return_value=Path("site-packages")),
                patch.object(sintia_gpu_setup, "_has_gpu_backend", return_value=True),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                result = sintia_gpu_setup.prepare_gpu(env_file)

            self.assertEqual(result, 0)
            self.assertIn('SINTIA_ASR_USE_GPU="auto"', env_file.read_text(encoding="utf-8"))
            build.assert_called_once()

    def test_build_environment_removes_sintia_secrets_and_generator_override(self):
        with patch.dict(
            os.environ,
            {
                "ANTHROPIC_API_KEY": "not-forwarded",
                "SINTIA_SETUP_GPU_CHOICE": "yes",
                "CMAKE_GENERATOR": "Ninja",
                "PIP_INDEX_URL": "https://example.invalid/simple",
            },
            clear=False,
        ):
            environment = sintia_gpu_setup._build_environment(Path("C:/VulkanSDK"))

        self.assertNotIn("ANTHROPIC_API_KEY", environment)
        self.assertNotIn("SINTIA_SETUP_GPU_CHOICE", environment)
        self.assertNotIn("CMAKE_GENERATOR", environment)
        self.assertEqual(environment["PIP_INDEX_URL"], "https://example.invalid/simple")
        if sintia_gpu_setup.sys.platform.startswith("linux"):
            self.assertIn("-DCMAKE_INSTALL_RPATH=$ORIGIN", environment["CMAKE_ARGS"])
            self.assertIn("-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON", environment["CMAKE_ARGS"])

    def test_broken_whisper_binding_does_not_report_gpu_backend(self):
        with (
            patch.object(
                sintia_gpu_setup,
                "_module_directory",
                return_value=Path("site-packages"),
            ),
            patch("builtins.__import__", side_effect=ImportError("missing libwhisper")),
        ):
            self.assertEqual(sintia_gpu_setup._installed_gpu_backends(), [])


if __name__ == "__main__":
    unittest.main()
