"""Tests for the explicit Whisper GPU loading policy."""
import unittest

from sintia_gpu import load_whisper_with_gpu_policy


class FakeModel:
    calls = []

    def __init__(self, path, **options):
        type(self).calls.append(options)
        if options.get("context_params", {}).get("use_gpu"):
            raise RuntimeError("mock GPU initialization failure")


class WorkingGPUModel:
    calls = []

    def __init__(self, path, **options):
        type(self).calls.append(options)


class WhisperGPUPolicyTests(unittest.TestCase):
    def setUp(self):
        FakeModel.calls.clear()
        WorkingGPUModel.calls.clear()

    def test_gpu_missing_and_forced_reports_cpu_fallback(self):
        result = load_whisper_with_gpu_policy(
            FakeModel, "model.bin", {}, requested_gpu=True, available_backends=[]
        )
        self.assertFalse(result.using_gpu)
        self.assertEqual(result.status, "cpu_backend_unavailable")
        self.assertIn("backend GPU compilado", result.fallback_reason)
        self.assertIs(result.model.__class__, FakeModel)
        self.assertEqual(FakeModel.calls[-1]["context_params"], {"use_gpu": False})

    def test_auto_without_backend_uses_cpu_without_false_error(self):
        result = load_whisper_with_gpu_policy(
            FakeModel, "model.bin", {}, requested_gpu=None, available_backends=[]
        )
        self.assertFalse(result.using_gpu)
        self.assertEqual(result.status, "cpu_backend_unavailable")
        self.assertEqual(result.fallback_reason, "")

    def test_gpu_initialization_failure_falls_back_and_explains_why(self):
        result = load_whisper_with_gpu_policy(
            FakeModel, "model.bin", {}, requested_gpu=True, available_backends=["VULKAN"]
        )
        self.assertFalse(result.using_gpu)
        self.assertEqual(result.status, "cpu_gpu_initialization_failed")
        self.assertIn("mock GPU initialization failure", result.fallback_reason)
        self.assertEqual(len(FakeModel.calls), 2)
        self.assertEqual(FakeModel.calls[0]["context_params"], {"use_gpu": True})
        self.assertEqual(FakeModel.calls[1]["context_params"], {"use_gpu": False})

    def test_gpu_backend_initialization_is_reported_separately(self):
        result = load_whisper_with_gpu_policy(
            WorkingGPUModel, "model.bin", {}, requested_gpu=True, available_backends=["vulkan"]
        )
        self.assertTrue(result.using_gpu)
        self.assertEqual(result.status, "gpu_backend_initialized")
        self.assertEqual(WorkingGPUModel.calls[0]["context_params"], {"use_gpu": True})

    def test_cpu_forced_does_not_attempt_gpu(self):
        result = load_whisper_with_gpu_policy(
            FakeModel, "model.bin", {}, requested_gpu=False, available_backends=["CUDA"]
        )
        self.assertFalse(result.using_gpu)
        self.assertEqual(result.status, "cpu_forced")
        self.assertEqual(len(FakeModel.calls), 1)
        self.assertEqual(FakeModel.calls[0]["context_params"], {"use_gpu": False})


if __name__ == "__main__":
    unittest.main()
