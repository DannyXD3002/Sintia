import contextlib
import io
from types import SimpleNamespace
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sintia_benchmark
from sintia_benchmark import (
    benchmark_backend,
    choose_best_result,
    gpu_backend_names,
    gpu_inventory,
    main,
    thread_candidates,
    update_env_file,
)


class BenchmarkConfigurationTests(unittest.TestCase):
    def test_thread_candidates_cover_available_cpu_without_exceeding_limit(self):
        self.assertEqual(thread_candidates(1), [1])
        self.assertEqual(thread_candidates(6), [1, 2, 4, 6])
        self.assertEqual(thread_candidates(64), [1, 2, 4, 8, 16, 24, 32])

    def test_gpu_backends_are_only_enabled_when_whisper_reports_them(self):
        self.assertEqual(gpu_backend_names("CPU: AVX2 = 1 | CUDA = 0"), [])
        self.assertEqual(
            gpu_backend_names("CPU: AVX2 = 1 | GGML_CUDA = 1 | VULKAN = 1"),
            ["CUDA", "VULKAN"],
        )

    def test_vulkan_backend_is_detected_from_its_bundled_library(self):
        with tempfile.TemporaryDirectory() as directory:
            module_dir = Path(directory)
            (module_dir / "ggml-vulkan-example.dll").touch()

            self.assertEqual(gpu_backend_names("CPU: AVX2 = 1", module_dir), ["VULKAN"])

    def test_vulkan_backend_is_detected_from_linux_shared_library(self):
        with tempfile.TemporaryDirectory() as directory:
            module_dir = Path(directory)
            (module_dir / "libggml-vulkan.so").touch()

            self.assertEqual(gpu_backend_names("", module_dir), ["VULKAN"])

    def test_windows_gpu_inventory_merges_native_and_cim_adapters(self):
        with (
            patch.object(sintia_benchmark, "os", SimpleNamespace(name="nt")),
            patch.object(
                sintia_benchmark.shutil,
                "which",
                side_effect=lambda name: "powershell.exe" if name == "powershell.exe" else None,
            ),
            patch.object(
                sintia_benchmark,
                "_windows_gpu_inventory",
                return_value=["Intel(R) HD Graphics 620"],
            ),
            patch.object(
                sintia_benchmark,
                "_run_output",
                return_value='["Intel(R) HD Graphics 620", "NVIDIA GeForce RTX 4080"]',
            ),
        ):
            devices = gpu_inventory()

        self.assertEqual(
            devices,
            ["Intel(R) HD Graphics 620", "NVIDIA GeForce RTX 4080"],
        )

    def test_windows_gpu_inventory_allows_cold_powershell_startup(self):
        with (
            patch.object(sintia_benchmark, "os", SimpleNamespace(name="nt")),
            patch.object(
                sintia_benchmark.shutil,
                "which",
                side_effect=lambda name: "powershell.exe" if name == "powershell.exe" else None,
            ),
            patch.object(sintia_benchmark, "_windows_gpu_inventory", return_value=[]),
            patch.object(
                sintia_benchmark,
                "_run_output",
                return_value='"Intel(R) HD Graphics 620"',
            ) as run_output,
        ):
            devices = gpu_inventory()

        self.assertEqual(devices, ["Intel(R) HD Graphics 620"])
        self.assertEqual(run_output.call_args.kwargs["timeout"], 15.0)

    def test_best_result_uses_fastest_successful_configuration(self):
        results = [
            {"seconds": 2.4, "threads": 4, "use_gpu": False},
            {"seconds": 1.7, "threads": 2, "use_gpu": True},
        ]
        self.assertIs(choose_best_result(results), results[1])
        with self.assertRaises(ValueError):
            choose_best_result([])

    def test_benchmark_settings_replace_old_values_and_preserve_other_config(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "env"
            env_file.write_text(
                'ANTHROPIC_API_KEY=keep-private\n'
                'SINTIA_ASR_THREADS="2"\n'
                'SINTIA_ASR_THREADS="3"\n'
                'SINTIA_ASR_USE_GPU="auto"\n'
                'SINTIA_MIC="USB mic"\n',
                encoding="utf-8",
            )

            update_env_file(
                env_file,
                {"SINTIA_ASR_THREADS": "8", "SINTIA_ASR_USE_GPU": "1"},
            )

            result = env_file.read_text(encoding="utf-8")
            self.assertIn("ANTHROPIC_API_KEY=keep-private", result)
            self.assertIn('SINTIA_MIC="USB mic"', result)
            self.assertEqual(result.count("SINTIA_ASR_THREADS="), 1)
            self.assertEqual(result.count("SINTIA_ASR_USE_GPU="), 1)
            self.assertIn('SINTIA_ASR_THREADS="8"', result)
            self.assertIn('SINTIA_ASR_USE_GPU="1"', result)

    def test_missing_model_reports_a_clear_error(self):
        with tempfile.TemporaryDirectory() as directory:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                result = main(
                    [
                        "--model",
                        str(Path(directory) / "missing.bin"),
                        "--env-file",
                        str(Path(directory) / "env"),
                    ]
                )

        self.assertEqual(result, 1)
        self.assertIn("No existe el modelo Whisper", stderr.getvalue())


class BenchmarkExecutionTests(unittest.TestCase):
    def test_backend_benchmark_reuses_same_audio_and_tests_selected_threads(self):
        calls = []
        model_options = []

        class FakeModel:
            def __init__(self, _model_path, **options):
                model_options.append(options)

            def transcribe(self, audio, **options):
                calls.append((audio, options))

        class FakeMonitor:
            peak_process_bytes = 0
            min_available_ram = None
            peak_nvidia_vram = None

            def start(self):
                pass

            def stop(self):
                pass

        sample = object()
        with patch("sintia_benchmark.ResourceMonitor", FakeMonitor):
            with contextlib.redirect_stdout(io.StringIO()):
                results = benchmark_backend(
                    FakeModel, Path("model.bin"), sample, "CPU", False, [1, 2]
                )

        self.assertEqual([result["threads"] for result in results], [1, 2])
        self.assertEqual(model_options[0]["context_params"], {"use_gpu": False})
        self.assertEqual([options["n_threads"] for _, options in calls], [1, 1, 1, 2, 2])
        self.assertTrue(all(audio is sample for audio, _ in calls))
        self.assertTrue(all(options["print_progress"] for _, options in calls))


if __name__ == "__main__":
    unittest.main()
