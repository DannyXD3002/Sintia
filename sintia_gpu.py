"""Explicit GPU/CPU policy for loading the local Whisper.cpp model.

Hardware discovery and compiled-backend discovery are deliberately kept separate
from model initialization. A successful GPU model construction means that
whisper.cpp accepted the GPU-enabled context; pywhispercpp currently does not
expose a portable API to prove which device handled every inference operation.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WhisperGPUResult:
    model: Any
    using_gpu: bool
    status: str
    fallback_reason: str = ""


def load_whisper_with_gpu_policy(
    model_class: type,
    model_path: str | Path,
    options: dict,
    *,
    requested_gpu: bool | None,
    available_backends: list[str] | tuple[str, ...],
) -> WhisperGPUResult:
    """Load Whisper with explicit GPU eligibility and visible CPU fallback.

    requested_gpu=False: CPU only.
    requested_gpu=None: try GPU only when this Whisper build advertises a backend.
    requested_gpu=True: attempt GPU; if impossible, keep Sintia usable on CPU
    but return a reason that callers must report to the user/log.
    """
    model_options = dict(options)
    backends = tuple(dict.fromkeys(str(item).upper() for item in available_backends if item))

    def load_cpu():
        cpu_options = dict(model_options)
        cpu_options["context_params"] = {"use_gpu": False}
        return model_class(str(model_path), **cpu_options)

    if requested_gpu is False:
        return WhisperGPUResult(
            model=load_cpu(),
            using_gpu=False,
            status="cpu_forced",
        )

    if not backends:
        reason = (
            "No se detectó un backend GPU compilado en esta versión de Whisper.cpp. "
            "La GPU del equipo puede existir, pero esta compilación no puede utilizarla."
        )
        model = load_cpu()
        return WhisperGPUResult(
            model=model,
            using_gpu=False,
            status="cpu_backend_unavailable",
            fallback_reason=reason if requested_gpu is True else "",
        )

    gpu_options = dict(model_options)
    gpu_options["context_params"] = {"use_gpu": True}
    try:
        model = model_class(str(model_path), **gpu_options)
    except Exception as gpu_error:
        reason = (
            f"Whisper.cpp no pudo inicializar el modelo con backend GPU "
            f"({', '.join(backends)}): {gpu_error}"
        )
        # Preserve voice recognition availability, but never report this as GPU.
        model = load_cpu()
        return WhisperGPUResult(
            model=model,
            using_gpu=False,
            status="cpu_gpu_initialization_failed",
            fallback_reason=reason,
        )

    return WhisperGPUResult(
        model=model,
        using_gpu=True,
        status="gpu_backend_initialized",
    )
