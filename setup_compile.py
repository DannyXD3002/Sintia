"""Build and install a native, per-user Sintia bundle with PyInstaller."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

APP_NAME = "Sintia"
INSTALL_MARKER = ".sintia-managed-install.json"
VOSK_MODEL_NAME = "vosk-model-small-es-0.42"


def detect_platform() -> tuple[str, str]:
    if os.name == "nt":
        return "windows", "Windows"
    if sys.platform.startswith("linux"):
        try:
            release = platform.freedesktop_os_release()
            label = release.get("PRETTY_NAME") or release.get("ID") or "Linux"
        except (AttributeError, OSError):
            label = "Linux"
        return "linux", label
    raise RuntimeError(f"No hay un empaquetador configurado para {platform.system()}.")


def install_directory(platform_name: str) -> Path:
    if platform_name == "windows":
        local_app_data = Path(
            os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        )
        return local_app_data / "Programs" / APP_NAME
    if platform_name == "linux":
        return Path.home() / ".local" / "opt" / "sintia"
    raise ValueError(f"Plataforma no admitida: {platform_name}")


def _read_env_file(path: Path) -> dict[str, str]:
    values = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return values
    for line in lines:
        line = line.strip().removeprefix("export ").strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def config_file(platform_name: str) -> Path:
    if platform_name == "windows":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return root / APP_NAME / "env"
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "sintia" / "env"


def resolve_whisper_model(
    root: Path, platform_name: str, explicit_path: str | None = None
) -> Path | None:
    configured = explicit_path or os.environ.get("SINTIA_WHISPER_MODEL")
    if not configured:
        configured = _read_env_file(config_file(platform_name)).get("SINTIA_WHISPER_MODEL")
    if not configured:
        return None
    model_path = Path(configured).expanduser()
    if not model_path.is_absolute():
        model_path = root / model_path
    model_path = model_path.resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"El modelo Whisper configurado no existe: {model_path}")
    return model_path


def collect_data_files(root: Path, whisper_model: Path | None) -> list[tuple[Path, str]]:
    data_files = []
    vosk_dir = root / VOSK_MODEL_NAME
    if not (vosk_dir / "am" / "final.mdl").is_file():
        raise FileNotFoundError(f"El modelo Vosk está incompleto: {vosk_dir}")
    data_files.append((vosk_dir, VOSK_MODEL_NAME))

    voices_dir = root / "voices"
    if voices_dir.is_dir() and any(voices_dir.glob("*.onnx")):
        data_files.append((voices_dir, "voices"))

    if whisper_model is not None:
        data_files.append((whisper_model, f"models/whisper/{whisper_model.name}"))
    return data_files


def pyinstaller_command(
    root: Path,
    dist_parent: Path,
    work_parent: Path,
    platform_name: str,
    data_files: list[tuple[Path, str]],
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        APP_NAME,
        "--distpath",
        str(dist_parent),
        "--workpath",
        str(work_parent / "work"),
        "--specpath",
        str(work_parent / "spec"),
        "--collect-all",
        "pywhispercpp",
        "--collect-all",
        "vosk",
        "--collect-all",
        "sounddevice",
        "--collect-all",
        "pyttsx3",
        "--copy-metadata",
        "anthropic",
        "--copy-metadata",
        "pywhispercpp",
    ]
    if importlib.util.find_spec("piper") is not None:
        command.extend(["--collect-all", "piper"])
    if platform_name == "windows":
        command.extend(["--windowed", "--hidden-import", "pyttsx3.drivers.sapi5"])
        data_separator = ";"
    else:
        command.extend(["--hidden-import", "pyttsx3.drivers.espeak"])
        data_separator = ":"
    for source, destination in data_files:
        command.extend(["--add-data", f"{source}{data_separator}{destination}"])
    command.append(str(root / "sintia.py"))
    return command


def _ensure_managed_install(target: Path):
    if not target.exists():
        return
    marker = target / INSTALL_MARKER
    if not marker.is_file():
        raise FileExistsError(
            f"No voy a reemplazar una carpeta no administrada: {target}"
        )
    try:
        metadata = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"No pude verificar la instalación existente en {target}: {error}") from error
    if metadata.get("managed_by") != APP_NAME:
        raise RuntimeError(f"La carpeta existente no pertenece a {APP_NAME}: {target}")


def _install_bundle(bundle: Path, target: Path, metadata: dict):
    _ensure_managed_install(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    (bundle / INSTALL_MARKER).write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    backup = None
    if target.exists():
        backup = target.with_name(f".{target.name}.backup-{uuid.uuid4().hex}")
        os.replace(target, backup)
    try:
        os.replace(bundle, target)
    except OSError:
        if backup is not None and backup.exists() and not target.exists():
            os.replace(backup, target)
        raise
    if backup is not None:
        shutil.rmtree(backup)


def build_and_install(
    root: Path,
    requested_platform: str | None = None,
    whisper_model_path: str | None = None,
) -> Path:
    root = root.resolve()
    detected, distribution = detect_platform()
    if requested_platform and requested_platform != detected:
        raise RuntimeError(
            f"Este equipo es {detected}; no se puede compilar {requested_platform} "
            "desde este sistema. Ejecuta el instalador en el sistema de destino."
        )
    target = install_directory(detected)
    _ensure_managed_install(target)
    whisper_model = resolve_whisper_model(root, detected, whisper_model_path)
    data_files = collect_data_files(root, whisper_model)
    target.parent.mkdir(parents=True, exist_ok=True)
    stage_parent = Path(tempfile.mkdtemp(prefix=".sintia-build-", dir=target.parent))
    bundle = stage_parent / APP_NAME
    try:
        with tempfile.TemporaryDirectory(prefix="sintia-pyinstaller-") as work_dir:
            command = pyinstaller_command(
                root, stage_parent, Path(work_dir), detected, data_files
            )
            print(f"Compilando Sintia para {distribution} ({detected})…", flush=True)
            print("El paquete incluye Vosk y los modelos Whisper/voz disponibles.", flush=True)
            result = subprocess.run(command, cwd=root, check=False)
            if result.returncode != 0:
                raise RuntimeError(
                    f"PyInstaller terminó con código {result.returncode}."
                )
        if detected == "windows":
            executable = bundle / "Sintia.exe"
        else:
            executable = bundle / "Sintia"
        if not executable.is_file():
            raise FileNotFoundError(
                f"PyInstaller terminó, pero no creó el ejecutable esperado: {executable}"
            )
        metadata = {
            "managed_by": APP_NAME,
            "platform": detected,
            "distribution": distribution,
            "installed_at": datetime.now(timezone.utc).isoformat(),
            "whisper_model": whisper_model.name if whisper_model else None,
        }
        _install_bundle(bundle, target, metadata)
        installed_executable = target / executable.name
        print(f"Instalación compilada lista: {installed_executable}", flush=True)
        print("El acceso directo del menú se actualizará al terminar.", flush=True)
        return installed_executable
    finally:
        if stage_parent.exists():
            shutil.rmtree(stage_parent)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compila e instala Sintia para este sistema.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--platform", choices=("windows", "linux"))
    parser.add_argument("--whisper-model", help="modelo Whisper que se incluirá en el paquete")
    args = parser.parse_args(argv)
    try:
        build_and_install(args.root, args.platform, args.whisper_model)
    except (FileNotFoundError, FileExistsError, OSError, RuntimeError, ValueError) as error:
        print(f"Error al compilar/instalar Sintia: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
