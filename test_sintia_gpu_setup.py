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

    def test_windows_vulkan_workspace_defaults_to_short_root(self):
        with (
            patch.object(sintia_gpu_setup.platform, "system", return_value="Windows"),
            patch.dict(os.environ, {"SystemDrive": "C:"}, clear=False),
        ):
            workspace = sintia_gpu_setup._vulkan_work_directory()

        self.assertEqual(str(workspace), r"C:\SintiaBuild")

    def test_vulkan_workspace_can_be_overridden(self):
        with patch.dict(
            os.environ,
            {"SINTIA_VULKAN_BUILD_DIR": r"D:\Builds\Sintia"},
            clear=False,
        ):
            workspace = sintia_gpu_setup._vulkan_work_directory()

        self.assertEqual(str(workspace), r"D:\Builds\Sintia")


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
        if os.name == "nt":
            self.assertEqual(environment["CMAKE_GENERATOR"], "Visual Studio 17 2022")
            self.assertEqual(environment["CMAKE_GENERATOR_PLATFORM"], "x64")
        else:
            self.assertNotIn("CMAKE_GENERATOR", environment)
        self.assertEqual(environment["PIP_INDEX_URL"], "https://example.invalid/simple")
        if sintia_gpu_setup.sys.platform.startswith("linux"):
            self.assertIn("-DCMAKE_INSTALL_RPATH=$ORIGIN", environment["CMAKE_ARGS"])
            self.assertIn("-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON", environment["CMAKE_ARGS"])


    def test_windows_build_environment_uses_vs_generator_without_compiler_overrides(self):
        environment = {
            "PATH": "C:/Windows/System32",
            "CC": "broken-cl-path",
            "CXX": "broken-cl-path",
            "CMAKE_C_COMPILER": "broken-cl-path",
            "CMAKE_CXX_COMPILER": "broken-cl-path",
        }
        sintia_gpu_setup._configure_windows_build_environment(
            environment, Path("C:/VulkanSDK")
        )

        self.assertEqual(environment["CMAKE_GENERATOR"], "Visual Studio 17 2022")
        self.assertEqual(environment["CMAKE_GENERATOR_PLATFORM"], "x64")
        self.assertEqual(environment["VULKAN_SDK"], "C:/VulkanSDK")
        for key in ("CC", "CXX", "CMAKE_C_COMPILER", "CMAKE_CXX_COMPILER"):
            self.assertNotIn(key, environment)

    def test_vulkan_build_failure_records_cpu_fallback_and_real_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "env"
            stdout, stderr = io.StringIO(), io.StringIO()
            with (
                patch.object(sintia_gpu_setup.platform, "system", return_value="Windows"),
                patch.object(sintia_gpu_setup, "gpu_inventory", return_value=["Intel UHD"]),
                patch.object(sintia_gpu_setup, "_installed_gpu_backends", return_value=[]),
                patch.object(sintia_gpu_setup, "_confirm_install", return_value=True),
                patch.object(
                    sintia_gpu_setup,
                    "_ensure_windows_toolchain",
                    return_value=(Path("VsDevCmd.bat"), Path("C:/VulkanSDK"), "git"),
                ),
                patch.object(
                    sintia_gpu_setup,
                    "_build_and_install_vulkan",
                    side_effect=RuntimeError("No CMAKE_C_COMPILER could be found"),
                ),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                result = sintia_gpu_setup.prepare_gpu(env_file)

            self.assertEqual(result, 0)
            self.assertIn('SINTIA_ASR_USE_GPU="0"', env_file.read_text(encoding="utf-8"))
            self.assertIn("No CMAKE_C_COMPILER could be found", stderr.getvalue())
            self.assertIn("Se continuará con CPU", stderr.getvalue())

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


    def test_build_step_persists_command_stdout_and_stderr(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log_path = root / "logs" / "vulkan-build.log"
            completed = __import__("subprocess").CompletedProcess(
                args=["cmake", "--build", "."],
                returncode=0,
                stdout="Vulkan shader target built",
                stderr="compiler diagnostic",
            )
            with patch.object(sintia_gpu_setup.subprocess, "run", return_value=completed):
                sintia_gpu_setup._run_build_step(
                    ["cmake", "--build", "."],
                    log_path=log_path,
                    cwd=root,
                    environment={"GGML_VULKAN": "1"},
                    label="test CMake build",
                )

            log = log_path.read_text(encoding="utf-8")
            self.assertIn("COMANDO:", log)
            self.assertIn("cmake --build .", log)
            self.assertIn("Vulkan shader target built", log)
            self.assertIn("compiler diagnostic", log)
            self.assertIn("CODIGO DE SALIDA: 0", log)


    def test_nested_vulkan_shader_project_inherits_visual_studio_generator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cmake_file = (
                root / "ggml" / "src" / "ggml-vulkan" / "CMakeLists.txt"
            )
            cmake_file.parent.mkdir(parents=True)
            cmake_file.write_text(
                "include(ExternalProject)\n"
                "ExternalProject_Add(\n"
                "    vulkan-shaders-gen\n"
                "    SOURCE_DIR ./vulkan-shaders\n"
                "    CMAKE_ARGS -DCMAKE_INSTALL_PREFIX=${CMAKE_BINARY_DIR}/$<CONFIG>\n"
                "               -DCMAKE_INSTALL_BINDIR=.\n"
                "               -DCMAKE_BUILD_TYPE=$<CONFIG>\n"
                ")\n",
                encoding="utf-8",
            )
            log_path = root / "vulkan-build.log"

            sintia_gpu_setup._patch_vulkan_shader_generator_cmake(root, log_path)
            patched = cmake_file.read_text(encoding="utf-8")

            self.assertIn('CMAKE_GENERATOR "${CMAKE_GENERATOR}"', patched)
            self.assertIn(
                'CMAKE_GENERATOR_PLATFORM "${CMAKE_GENERATOR_PLATFORM}"',
                patched,
            )
            self.assertIn(
                'CMAKE_GENERATOR_TOOLSET "${CMAKE_GENERATOR_TOOLSET}"',
                patched,
            )
            self.assertIn(
                'CMAKE_GENERATOR_INSTANCE "${CMAKE_GENERATOR_INSTANCE}"',
                patched,
            )
            self.assertIn(
                '-DCMAKE_C_COMPILER:FILEPATH=${CMAKE_C_COMPILER}',
                patched,
            )
            self.assertIn(
                '-DCMAKE_CXX_COMPILER:FILEPATH=${CMAKE_CXX_COMPILER}',
                patched,
            )

            # Running the patch twice must not duplicate the options.
            sintia_gpu_setup._patch_vulkan_shader_generator_cmake(root, log_path)
            self.assertEqual(
                patched.count("CMAKE_GENERATOR_PLATFORM"),
                cmake_file.read_text(encoding="utf-8").count(
                    "CMAKE_GENERATOR_PLATFORM"
                ),
            )


if __name__ == "__main__":
    unittest.main()
