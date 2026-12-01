"""Benchmark Whisper locally and tune Sintia's CPU/GPU settings."""

from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SAMPLE_RATE = 16000
SAMPLE_SECONDS = 6
BENCHMARK_RUNS = 2
MAX_THREADS = 32
ENV_KEYS = {"SINTIA_ASR_THREADS", "SINTIA_ASR_USE_GPU"}


def thread_candidates(cpu_count: int) -> list[int]:
    limit = max(1, min(cpu_count, MAX_THREADS))
    return sorted({count for count in (1, 2, 4, 8, 16, 24, 32, limit) if count <= limit})


def gpu_backend_names(system_info: str, module_dir: Path | None = None) -> list[str]:
    backends = ("CUDA", "VULKAN", "METAL", "HIP", "SYCL")
    supported = [
        backend
        for backend in backends
        if re.search(rf"(?:GGML_)?{backend}\s*=\s*1\b", system_info, re.IGNORECASE)
    ]
    if "VULKAN" not in supported and module_dir is not None:
        library_dirs = (
            module_dir,
            module_dir / "pywhispercpp.libs",
            module_dir.parent / "pywhispercpp.libs",
        )
        if any(
            path.is_file()
            for directory in library_dirs
            for pattern in ("ggml-vulkan*", "libggml-vulkan*")
            for path in directory.glob(pattern)
        ):
            supported.append("VULKAN")
    return supported


def choose_best_result(results: list[dict]) -> dict:
    if not results:
        raise ValueError("No hay resultados válidos de rendimiento.")
    return min(results, key=lambda result: result["seconds"])


def _system_memory() -> tuple[int | None, int | None]:
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(status)
        kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys), int(status.ullAvailPhys)
        return None, None

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        values = {}
        for line in meminfo.read_text(encoding="ascii").splitlines():
            match = re.match(r"(MemTotal|MemAvailable):\s+(\d+)\s+kB", line)
            if match:
                values[match.group(1)] = int(match.group(2)) * 1024
        return values.get("MemTotal"), values.get("MemAvailable")
    return None, None


def _process_memory() -> int | None:
    if os.name == "nt":
        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        process = kernel32.GetCurrentProcess()
        psapi = ctypes.WinDLL("Psapi", use_last_error=True)
        get_process_memory_info = psapi.GetProcessMemoryInfo
        get_process_memory_info.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ProcessMemoryCounters),
            ctypes.c_ulong,
        ]
        get_process_memory_info.restype = ctypes.c_int
        if get_process_memory_info(process, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
        return None

    status = Path("/proc/self/status")
    if status.is_file():
        for line in status.read_text(encoding="ascii").splitlines():
            match = re.match(r"VmRSS:\s+(\d+)\s+kB", line)
            if match:
                return int(match.group(1)) * 1024
    return None


def _run_output(command: list[str], timeout: float = 3.0) -> str:
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _nvidia_memory_used() -> int | None:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return None
    output = _run_output(
        [
            executable,
            "--query-gpu=memory.used",
            "--format=csv,noheader,nounits",
        ]
    )
    values = []
    for line in output.splitlines():
        match = re.search(r"\d+", line)
        if match:
            values.append(int(match.group()) * 1024 * 1024)
    return sum(values) if values else None


def _windows_gpu_inventory() -> list[str]:
    from ctypes import wintypes

    class DisplayDevice(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("DeviceName", wintypes.WCHAR * 32),
            ("DeviceString", wintypes.WCHAR * 128),
            ("StateFlags", wintypes.DWORD),
            ("DeviceID", wintypes.WCHAR * 128),
            ("DeviceKey", wintypes.WCHAR * 128),
        ]

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enumerate_devices = user32.EnumDisplayDevicesW
        enumerate_devices.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(DisplayDevice),
            wintypes.DWORD,
        ]
        enumerate_devices.restype = wintypes.BOOL
    except (AttributeError, OSError):
        return []

    devices, seen = [], set()
    for index in range(64):
        device = DisplayDevice()
        device.cb = ctypes.sizeof(device)
        if not enumerate_devices(None, index, ctypes.byref(device), 0):
            break
        name = device.DeviceString.strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            devices.append(name)
    return devices


def gpu_inventory() -> list[str]:
    devices = []
    executable = shutil.which("nvidia-smi")
    if executable:
        output = _run_output(
            [
                executable,
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ]
        )
        if output:
            devices.extend(
                line.split(",", 1)[0].strip()
                for line in output.splitlines()
                if line.strip()
            )

    if os.name == "nt":
        devices.extend(_windows_gpu_inventory())
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if powershell:
            output = _run_output(
                [
                    powershell,
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_VideoController | "
                    "Select-Object -ExpandProperty Name | ConvertTo-Json -Compress",
                ],
                timeout=15.0,
            )
            if output:
                try:
                    parsed = json.loads(output)
                    if isinstance(parsed, str):
                        devices.append(parsed)
                    elif isinstance(parsed, list):
                        devices.extend(
                            device for device in parsed if isinstance(device, str)
                        )
                except (ValueError, TypeError):
                    devices.extend(
                        line.strip() for line in output.splitlines() if line.strip()
                    )

    unique_devices = []
    seen_devices = set()
    for device in devices:
        name = device.strip()
        if name and name.casefold() not in seen_devices:
            seen_devices.add(name.casefold())
            unique_devices.append(name)
    if unique_devices:
        return unique_devices

    drm = Path("/sys/class/drm")
    vendors = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
    found = set()
    if drm.is_dir():
        for vendor_file in drm.glob("card[0-9]*/device/vendor"):
            vendor_id = vendor_file.read_text(encoding="ascii").strip().lower()
            if vendor_id in vendors:
                found.add(vendors[vendor_id])
    return sorted(found)


def _cpu_name() -> str:
    processor = platform.processor().strip()
    if processor:
        return processor
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith(("model name", "hardware")) and ":" in line:
                return line.split(":", 1)[1].strip()
    return platform.machine() or "desconocido"


class ResourceMonitor:
    def __init__(self):
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self._lock = threading.Lock()
        self.peak_process_bytes = 0
        self.min_available_ram: int | None = None
        self.peak_nvidia_vram: int | None = None

    def _sample(self):
        process_bytes = _process_memory()
        _, available_ram = _system_memory()
        nvidia_vram = _nvidia_memory_used()
        with self._lock:
            if process_bytes is not None:
                self.peak_process_bytes = max(self.peak_process_bytes, process_bytes)
            if available_ram is not None:
                self.min_available_ram = (
                    available_ram
                    if self.min_available_ram is None
                    else min(self.min_available_ram, available_ram)
                )
            if nvidia_vram is not None:
                self.peak_nvidia_vram = (
                    nvidia_vram
                    if self.peak_nvidia_vram is None
                    else max(self.peak_nvidia_vram, nvidia_vram)
                )

    def _sample_loop(self):
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(0.5)
        self._sample()

    def start(self):
        self._sample()
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join()


def _format_bytes(value: int | None) -> str:
    if value is None:
        return "n/d"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return "n/d"


def _benchmark_audio(numpy):
    samples = numpy.arange(SAMPLE_RATE * SAMPLE_SECONDS, dtype=numpy.float32)
    time_axis = samples / SAMPLE_RATE
    envelope = numpy.square(numpy.maximum(0.0, numpy.sin(2.0 * numpy.pi * 3.2 * time_axis)))
    fundamental = 140.0 + 26.0 * numpy.sin(2.0 * numpy.pi * 0.37 * time_axis)
    phase = 2.0 * numpy.pi * fundamental * time_axis
    signal = envelope * (
        numpy.sin(phase)
        + 0.35 * numpy.sin(2.0 * phase)
        + 0.15 * numpy.sin(3.0 * phase)
    )
    return (0.12 * signal).astype(numpy.float32)


def _run_inference(model, audio, threads: int):
    model.transcribe(
        audio,
        language="es",
        n_threads=threads,
        no_speech_thold=1.0,
        max_tokens=16,
        print_progress=True,
        print_realtime=False,
    )


def benchmark_backend(
    Model, model_path: Path, audio, backend: str, use_gpu: bool, candidates: list[int]
) -> list[dict]:
    context_params = {"use_gpu": use_gpu}
    print(f"\nMidiendo Whisper en {backend}...", flush=True)
    monitor = ResourceMonitor()
    monitor.start()
    try:
        model = Model(
            str(model_path),
            context_params=context_params,
            n_threads=candidates[0],
            print_progress=False,
            print_realtime=False,
        )
        _run_inference(model, audio, candidates[0])
        results = []
        for threads in candidates:
            durations = []
            cpu_start = time.process_time()
            try:
                for _ in range(BENCHMARK_RUNS):
                    start = time.perf_counter()
                    _run_inference(model, audio, threads)
                    durations.append(max(time.perf_counter() - start, 1e-6))
            except Exception as ex:
                print(f"  {threads} hilos: prueba no disponible ({ex})", flush=True)
                continue
            elapsed_cpu = time.process_time() - cpu_start
            median_seconds = max(statistics.median(durations), 1e-6)
            cpu_percent = 100.0 * elapsed_cpu / max(sum(durations), 1e-6)
            results.append(
                {
                    "backend": backend,
                    "use_gpu": use_gpu,
                    "threads": threads,
                    "seconds": median_seconds,
                    "rtf": SAMPLE_SECONDS / median_seconds,
                    "cpu_percent": cpu_percent,
                }
            )
            print(
                f"  {threads:>2} hilos: {median_seconds:.2f} s "
                f"({SAMPLE_SECONDS / median_seconds:.2f}x tiempo real, "
                f"CPU {cpu_percent:.0f}%)",
                flush=True,
            )
        del model
        gc.collect()
        return results
    finally:
        monitor.stop()
        print(
            "  Recursos observados: pico del proceso "
            f"{_format_bytes(monitor.peak_process_bytes)}, RAM disponible mínima "
            f"{_format_bytes(monitor.min_available_ram)}, VRAM NVIDIA usada máxima "
            f"{_format_bytes(monitor.peak_nvidia_vram)}.",
            flush=True,
        )


def update_env_file(env_file: Path, values: dict[str, str]):
    env_file = Path(env_file)
    env_file.parent.mkdir(parents=True, exist_ok=True)
    old_lines = (
        env_file.read_text(encoding="utf-8-sig").splitlines()
        if env_file.exists()
        else []
    )
    kept_lines = [
        line
        for line in old_lines
        if not any(re.match(rf"^\s*{re.escape(key)}=", line) for key in ENV_KEYS)
    ]
    new_lines = kept_lines + [f'{key}="{value}"' for key, value in values.items()]
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".sintia-benchmark-", dir=str(env_file.parent), text=True
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            output.write("\n".join(new_lines) + "\n")
        if os.name != "nt":
            os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, env_file)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def run_benchmark(model_path: Path, env_file: Path) -> int:
    if not model_path.is_file():
        raise FileNotFoundError(f"No existe el modelo Whisper: {model_path}")

    import numpy
    import _pywhispercpp
    from pywhispercpp.model import Model

    total_ram, available_ram = _system_memory()
    cpu_count = os.cpu_count() or 1
    gpu_devices = gpu_inventory()
    system_info = str(_pywhispercpp.whisper_print_system_info())
    supported_backends = gpu_backend_names(system_info, Path(_pywhispercpp.__file__).parent)

    print("Diagnóstico del equipo:")
    print(f"  Sistema: {platform.platform()}")
    print(f"  CPU: {_cpu_name()} ({cpu_count} hilos lógicos)")
    print(
        f"  RAM: {_format_bytes(total_ram)} total, "
        f"{_format_bytes(available_ram)} disponible antes de la prueba"
    )
    print(f"  GPU(s): {', '.join(gpu_devices) if gpu_devices else 'no detectada'}")
    print(f"  Whisper.cpp: {system_info}")

    candidates = thread_candidates(cpu_count)
    print(
        f"\nSe compararán las mismas muestras de {SAMPLE_SECONDS} s "
        f"con {BENCHMARK_RUNS} repeticiones por ajuste; hilos probados: {candidates}."
    )
    audio = _benchmark_audio(numpy)
    results = benchmark_backend(Model, model_path, audio, "CPU", False, candidates)

    if supported_backends:
        try:
            results.extend(
                benchmark_backend(
                    Model,
                    model_path,
                    audio,
                    "+".join(supported_backends),
                    True,
                    candidates,
                )
            )
        except Exception as ex:
            print(f"\nNo pude completar la prueba GPU; se usará la mejor prueba CPU: {ex}")
    elif gpu_devices:
        print(
            "\nHay GPU(s), pero el motor Whisper instalado no anuncia soporte CUDA/Vulkan/Metal/HIP/SYCL. "
            "No se puede medir ni activar la GPU con esta compilación; se calibrará CPU."
        )
    else:
        print("\nNo hay backend Whisper de GPU disponible; se calibrará CPU.")

    best = choose_best_result(results)
    values = {
        "SINTIA_ASR_THREADS": str(best["threads"]),
        "SINTIA_ASR_USE_GPU": "1" if best["use_gpu"] else "0",
    }
    update_env_file(env_file, values)
    print(
        "\nConfiguración seleccionada: "
        f"{best['backend']}, {best['threads']} hilos, "
        f"{best['seconds']:.2f} s para {SAMPLE_SECONDS} s de audio."
    )
    print(f"Guardada en: {env_file}")
    print("Reinicia Sintia para aplicar el ajuste.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mide y ajusta Whisper para este equipo.")
    parser.add_argument("--model", required=True, type=Path, help="ruta al modelo Whisper local")
    parser.add_argument("--env-file", required=True, type=Path, help="archivo de configuración local")
    args = parser.parse_args(argv)
    try:
        return run_benchmark(args.model, args.env_file)
    except (ImportError, OSError, RuntimeError, ValueError) as ex:
        print(f"Error en la prueba de rendimiento: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
