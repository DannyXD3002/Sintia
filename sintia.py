#!/usr/bin/env python3
"""Sintia — asistente de voz con bolita. Siempre escucha; responde al decir «Sintia».

    python sintia.py            abre la bolita
    python sintia.py --doctor   revisa qué falta instalar o configurar
    python sintia.py --ping     igual, y además prueba la clave de API con una llamada mínima
"""

from __future__ import annotations

import argparse
from collections import deque
import concurrent.futures
import json
import logging
import os
import platform
import queue
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

from sintia_audio import (
    out_candidates as _out_candidates,
    pick_mic as _pick_mic,
    pick_rate as _pick_rate,
    rms_level,
)
from sintia_memory import LocalMemory
from sintia_model import (
    MAX_HISTORY,
    MAX_HISTORY_CHARS,
    ClaudeConversation,
    SentenceChunker,
    friendly_error as _friendly_error,
    load_history as _load_history,
    save_history as _save_history,
    system_prompt,
    trim_history,
)
from sintia_ui import OrbView
from sintia_voice import Voice, clean_for_speech, subtitle_pieces
from sintia_smart_home import (
    HomeAssistantController,
    HomeAssistantError,
    parse_light_command,
)
from sintia_esp32 import Esp32Controller, Esp32Error, parse_esp32_command
from sintia_benchmark import gpu_backend_names, gpu_inventory
from sintia_gpu import load_whisper_with_gpu_policy

# Las dependencias se importan con cuidado: si alguna falta, la app (o --doctor)
# explica qué hace falta en vez de morir con un traceback.
_TK_ERROR = _SD_ERROR = _VOSK_ERROR = _ANTHROPIC_ERROR = None
_NUMPY_ERROR = _WHISPER_ERROR = None
np = None
WhisperCppModel = None
try:
    import tkinter as tk
except ImportError as _ex:  # falta python3-tk
    tk, _TK_ERROR = None, _ex
try:
    import sounddevice as sd
except (ImportError, OSError) as _ex:  # OSError = falta libportaudio2
    sd, _SD_ERROR = None, _ex
try:
    from vosk import KaldiRecognizer, Model, SetLogLevel
except (ImportError, OSError) as _ex:
    KaldiRecognizer = Model = SetLogLevel = None
    _VOSK_ERROR = _ex
try:
    import anthropic
except ImportError as _ex:
    anthropic, _ANTHROPIC_ERROR = None, _ex
try:
    import numpy as np
except ImportError as _ex:
    np, _NUMPY_ERROR = None, _ex
try:
    from pywhispercpp.model import Model as WhisperCppModel
except (ImportError, OSError) as _ex:
    WhisperCppModel, _WHISPER_ERROR = None, _ex

log = logging.getLogger("sintia")

APP_DIR = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
).resolve()
APP_VERSION = "0.4.0"
if os.name == "nt":
    _config_root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    _data_root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    ENV_FILE = _config_root / "Sintia" / "env"
    DATA_DIR = _data_root / "Sintia"
else:
    ENV_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "sintia" / "env"
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "sintia"
HISTORY_FILE = DATA_DIR / "history.json"
LOG_FILE = DATA_DIR / "logs" / "sintia.log"

def load_env_file():
    """Carga las variables de ~/.config/sintia/env (sin pisar las del entorno)."""
    try:
        contents = ENV_FILE.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return
    except (OSError, UnicodeError) as ex:
        log.warning("No pude leer la configuración %s: %s", ENV_FILE, ex)
        return
    for line in contents.splitlines():
        line = line.strip().removeprefix("export ").strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env_file()  # antes de leer la configuración de abajo


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


# Umbral de voz para interrumpir a Sintia; configurable en el archivo env.
BARGE_IN_THRESHOLD = max(0.008, min(_env_float("SINTIA_BARGE_THRESHOLD", 0.028), 0.15))


def _default_piper_model() -> Path | None:
    """SINTIA_PIPER_MODEL, o la primera voz .onnx que haya en ./voices/."""
    explicit = os.environ.get("SINTIA_PIPER_MODEL", "").strip()
    if explicit:
        configured = Path(explicit).expanduser()
        if configured.is_file() or not getattr(sys, "frozen", False):
            return configured
        bundled = APP_DIR / "voices" / configured.name
        if bundled.is_file():
            return bundled
    found = sorted((APP_DIR / "voices").glob("*.onnx"))
    return found[0] if found else None


def _whisper_gpu_setting() -> bool | None:
    value = os.environ.get("SINTIA_ASR_USE_GPU", "").strip().lower()
    if value in {"", "auto"}:
        return None
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    log.warning("SINTIA_ASR_USE_GPU no es válido; se usará la selección automática del motor.")
    return None




# ----------------------------------------------------------------- Config
VOSK_MODEL_DIR = Path(
    os.environ.get("SINTIA_VOSK_MODEL", APP_DIR / "vosk-model-small-es-0.42")
).expanduser()
if getattr(sys, "frozen", False) and not VOSK_MODEL_DIR.is_dir():
    bundled_vosk = APP_DIR / "vosk-model-small-es-0.42"
    if bundled_vosk.is_dir():
        VOSK_MODEL_DIR = bundled_vosk
_whisper_path = os.environ.get("SINTIA_WHISPER_MODEL", "").strip()
WHISPER_MODEL_PATH = Path(_whisper_path).expanduser() if _whisper_path else None
if getattr(sys, "frozen", False) and WHISPER_MODEL_PATH and not WHISPER_MODEL_PATH.is_file():
    bundled_whisper = APP_DIR / "models" / "whisper" / WHISPER_MODEL_PATH.name
    if bundled_whisper.is_file():
        WHISPER_MODEL_PATH = bundled_whisper
# El instalador puede medir el mejor número de hilos en cada equipo.
try:
    _requested_whisper_threads = int(os.environ.get("SINTIA_ASR_THREADS", "2"))
except (TypeError, ValueError):
    _requested_whisper_threads = 2
WHISPER_THREADS = max(1, min(_requested_whisper_threads, os.cpu_count() or 2, 32))
WHISPER_USE_GPU = _whisper_gpu_setting()
CLAUDE_MODEL = os.environ.get("SINTIA_MODEL", "claude-haiku-5-5")
WORKSPACE_ID = os.environ.get("ANTHROPIC_WORKSPACE_ID", "").strip()  # solo si tu clave no es de un workspace
MIC_WANTED = os.environ.get("SINTIA_MIC", "").strip()                # número o parte del nombre
PIPER_MODEL = _default_piper_model()
PIPER_SPEED = max(0.5, _env_float("SINTIA_SPEED", 1.0))              # 1.0 normal, 1.2 más rápida
REMEMBER = os.environ.get("SINTIA_REMEMBER", "1") != "0"             # recordar la charla entre sesiones
SPEAKER_WANTED = os.environ.get("SINTIA_SPEAKER", "").strip()        # número o parte del nombre
DEBUG = os.environ.get("SINTIA_DEBUG", "") == "1"


def _silence_alsa():
    """ALSA imprime cientos de líneas 'unable to open slave' al probar salidas; aquí se callan."""
    if sys.platform != "linux":
        return
    try:
        import ctypes
        handler_t = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p)
        global _ALSA_HANDLER
        _ALSA_HANDLER = handler_t(lambda *args: None)  # se guarda: si no, el recolector lo borra
        ctypes.cdll.LoadLibrary("libasound.so.2").snd_lib_error_set_handler(_ALSA_HANDLER)
    except Exception:  # noqa: BLE001
        pass


if not DEBUG:
    _silence_alsa()

# Vosk no conoce "sintia" y la parte en cosas como "si tia", "si dia", "sin tia", "cintia"...
# El patrón base cubre esa familia de sonidos. Si oyes otra variante con SINTIA_DEBUG=1,
# agrégala en el archivo env:  SINTIA_WAKE_EXTRA=sintra,sin tra
_BASE_WAKE = r"(?:s|c)i\s?n?\s?(?:t|d|th)[ií]a"
_EXTRA_WAKE = [w.strip() for w in os.environ.get("SINTIA_WAKE_EXTRA", "").split(",") if w.strip()]
WAKE_RE = re.compile(
    r"\b(?:" + "|".join([_BASE_WAKE] + [r"\s+".join(re.escape(p) for p in w.split()) for w in _EXTRA_WAKE]) + r")\b",
    re.I,
)
# "olvida todo", "borra la conversación", "reinicia la memoria"...
FORGET_RE = re.compile(r"\b(?:olvida|borra|reinicia)\b.*\b(?:todo|conversaci[oó]n|memoria|hablamos|charla)\b", re.I)

COMMAND_WAIT = 8                                    # s esperando la orden tras decir solo "Sintia"
FOLLOWUP_SECONDS = _env_float("SINTIA_FOLLOWUP", 6)  # s sin decir "Sintia" tras responder (0 = desactivar)
WHISPER_TIMEOUT = max(1.0, min(_env_float("SINTIA_ASR_TIMEOUT", 4.0), 30.0))

IDLE_MSG = "Di «Sintia» para hablarme"
LISTEN_MSG = "Te escucho…"
TRANSCRIBE_MSG = "Transcribiendo voz…"


def acquire_instance_lock(lock_path: Path):
    """Lock a file so a second app instance cannot load the voice models."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = lock_path.open("a+b")
    try:
        lock_file.seek(0, os.SEEK_END)
        if lock_file.tell() == 0:
            lock_file.write(b"\0")
            lock_file.flush()
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_file.close()
        return None
    return lock_file


def configure_logging():
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG if DEBUG else logging.INFO)
    if not any(getattr(handler, "_sintia_console", False) for handler in root_logger.handlers):
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(message)s"))
        console._sintia_console = True
        root_logger.addHandler(console)
    if any(getattr(handler, "_sintia_file", False) for handler in root_logger.handlers):
        return
    try:
        from logging.handlers import RotatingFileHandler
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
        )
    except OSError as ex:
        log.warning("No pude habilitar el registro local %s: %s", LOG_FILE, ex)
        return
    file_handler.setLevel(logging.WARNING)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(message)s")
    )
    file_handler._sintia_file = True
    root_logger.addHandler(file_handler)


# ---------------------------------------------------------------- Reconocimiento Whisper.cpp opcional
def whisper_audio_from_chunks(chunks: list[bytes], sample_rate: int):
    """Convierte PCM int16 mono a float32 mono de 16 kHz para whisper.cpp."""
    if np is None:
        raise RuntimeError(f"NumPy no está disponible: {_NUMPY_ERROR}")
    raw = b"".join(chunks)
    if len(raw) < 4:
        return np.zeros(1600, dtype=np.float32)
    samples = np.frombuffer(raw[: len(raw) - len(raw) % 2], dtype="<i2").astype(np.float32)
    samples /= 32768.0
    if sample_rate != 16000 and samples.size:
        target_count = max(1, int(round(samples.size * 16000 / sample_rate)))
        new_positions = np.linspace(0, max(0, samples.size - 1), target_count)
        samples = np.interp(new_positions, np.arange(samples.size, dtype=np.float64), samples).astype(np.float32)
    return samples


def _whisper_transcribe_sync(model, chunks: list[bytes], sample_rate: int) -> str:
    audio = whisper_audio_from_chunks(chunks, sample_rate)
    if audio.size < 1600:
        audio = np.pad(audio, (0, 1600 - audio.size))
    segments = model.transcribe(audio, language="es")
    return " ".join(
        str(getattr(segment, "text", "")).strip()
        for segment in segments
        if str(getattr(segment, "text", "")).strip()
    ).strip()


def _run_whisper_transcription(future, model, chunks: list[bytes], sample_rate: int):
    if not future.set_running_or_notify_cancel():
        return
    try:
        future.set_result(_whisper_transcribe_sync(model, chunks, sample_rate))
    except BaseException as ex:
        future.set_exception(ex)


# ---------------------------------------------------------------- Utilidades
def load_history() -> list:
    return _load_history(HISTORY_FILE)


def save_history(history: list):
    _save_history(history, HISTORY_FILE)


def pick_mic():
    return _pick_mic(sd, MIC_WANTED)


def pick_rate(dev_index, dev_info) -> int:
    return _pick_rate(sd, dev_index, dev_info)


def out_candidates() -> list:
    return _out_candidates(sd, SPEAKER_WANTED)


def make_client():
    kwargs = {"timeout": 20.0, "max_retries": 1}
    if WORKSPACE_ID:
        kwargs["default_headers"] = {"anthropic-workspace-id": WORKSPACE_ID}
    return anthropic.Anthropic(**kwargs)  # lee ANTHROPIC_API_KEY al crearse


def friendly_error(ex: Exception) -> str:
    return _friendly_error(ex, anthropic, CLAUDE_MODEL)


def save_key(key: str) -> bool:
    """Guarda la clave en ~/.config/sintia/env (permisos 600), conservando el resto del archivo."""
    try:
        ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(ENV_FILE.parent, 0o700)
        lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
        lines = [ln for ln in lines if not re.match(r"\s*(export\s+)?ANTHROPIC_API_KEY\s*=", ln)]
        lines.append(f"ANTHROPIC_API_KEY={key}")
        tmp = ENV_FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, ENV_FILE)
        return True
    except (OSError, UnicodeError) as ex:
        log.warning("No pude guardar la clave en %s: %s", ENV_FILE, ex)
        return False


# --------------------------------------------------------- Frases al vuelo
_ABBREV = {"sr", "sra", "srta", "dr", "dra", "lic", "ing", "prof", "etc", "av", "tel", "núm", "pág"}
_BOUNDARY = re.compile(r"[.!?…]+[\"')»”]*\s+|\s*\n+\s*")






# --------------------------------------------------------------------- Voz


# ---------------------------------------------------------------- Chequeos
def collect_problems() -> list[str]:
    """Lo imprescindible para arrancar. Lista vacía = todo bien."""
    problems = []
    if sd is None:
        problems.append(f"sounddevice no carga ({_SD_ERROR}). ¿Falta libportaudio2?")
    if Model is None:
        problems.append(f"vosk no carga ({_VOSK_ERROR}). Ejecuta ./setup.sh")
    if not (VOSK_MODEL_DIR / "am" / "final.mdl").is_file():
        problems.append(f"No encuentro el modelo Vosk completo en {VOSK_MODEL_DIR}")
    return problems


# -------------------------------------------------------------------- App
class SintiaApp:
    def __init__(self, root):
        self.root = root

        # Estado compartido (lo escriben los hilos, lo lee la animación)
        self.mode = "idle"
        self.status = IDLE_MSG
        self.level = 0.0
        self.busy = False       # hay un turno en marcha (pensando o hablando): el micrófono se ignora
        self.ready = False
        self.cancel = threading.Event()
        self.shutdown_event = threading.Event()
        self.tap = threading.Event()
        self.awake_until = 0.0
        self.deaf_until = 0.0
        self.reset_rec = False
        self._interrupt_lock = threading.Lock()
        self._whisper_lock = threading.Lock()
        self.fullscreen = True
        self.booting = False
        self.vosk = None
        self.whisper = None
        self.claude = None
        self.conversation: ClaudeConversation | None = None
        self.voice: Voice | None = None
        self.history = load_history() if REMEMBER else []
        self.memory_store = LocalMemory(DATA_DIR / "memory.sqlite3", enabled=REMEMBER)
        self.smart_home = HomeAssistantController(DATA_DIR / "home_assistant.json")
        self.esp32 = Esp32Controller(DATA_DIR / "esp32_lan.json")
        self.settings_window = None

        self.want_key = False       # lo levanta cualquier hilo; tick() (hilo de la ventana) abre el diálogo
        self.retry_text = None      # la orden que falló por clave inválida, para repetirla

        problems = collect_problems()
        should_boot = False
        if problems:
            for p in problems:
                log.error(p)
            self.status = problems[0] + "  (python sintia.py --doctor)"
        else:
            self.status = "Cargando…"
            should_boot = True

        self.view = OrbView(
            root,
            self._view_state,
            self.on_click,
            self.start_turn,
            self._on_frame,
            self.open_settings,
            IDLE_MSG,
        )
        root.bind("<F11>", self.toggle_fullscreen)
        root.bind("<Escape>", self.exit_fullscreen)
        root.protocol("WM_DELETE_WINDOW", self.close)

        if should_boot:
            self.start_boot()

    def _view_state(self):
        can_type = self.ready and not self.busy
        return self.mode, self.status, self.level, can_type

    def _on_frame(self):
        if self.want_key:
            invalid = self.want_key == "invalid"
            self.want_key = False
            self.prompt_key(invalid)

    def open_settings(self):
        if self.settings_window is not None:
            window = self.settings_window.window
            try:
                if window.winfo_exists():
                    window.deiconify()
                    window.lift()
                    return
            except tk.TclError:
                pass
        from sintia_settings_ui import HomeAssistantSettingsWindow

        self.settings_window = HomeAssistantSettingsWindow(
            self.root,
            self.smart_home,
            self.esp32,
            on_close=lambda: setattr(self, "settings_window", None),
        )

    # ------------------------------------------------------- Arranque
    def start_boot(self):
        if self.booting or self.ready:
            return
        self.booting = True
        threading.Thread(target=self.boot, daemon=True, name="boot").start()

    def boot(self):
        """Carga lo pesado fuera del hilo de la ventana, para que aparezca al instante."""
        try:
            self.set_state("thinking", "Preparando voz…")
            self.claude = None
            if anthropic is not None and os.environ.get("ANTHROPIC_API_KEY"):
                try:
                    self.claude = make_client()
                except Exception as ex:  # noqa: BLE001
                    log.warning("No pude preparar Claude; los controles locales seguirán disponibles: %s", ex)
            self.voice = Voice(
                self.cancel,
                self._set_level,
                self._show_subtitle,
                piper_model=PIPER_MODEL,
                piper_speed=PIPER_SPEED,
                sounddevice=sd,
                output_candidates=out_candidates,
            )
            if self.claude is not None:
                self.conversation = ClaudeConversation(
                    self.claude, CLAUDE_MODEL, self.history, self.cancel, self.voice.say, self.persist,
                    self.memory_store,
                )
            SetLogLevel(-1)
            self.set_state("thinking", "Cargando reconocimiento de voz…")
            self.vosk = Model(str(VOSK_MODEL_DIR))
            if WHISPER_MODEL_PATH:
                if not WHISPER_MODEL_PATH.is_file():
                    log.warning("No encuentro el modelo Whisper (%s); seguiré con Vosk.", WHISPER_MODEL_PATH)
                elif WhisperCppModel is None or np is None:
                    log.warning("pywhispercpp/NumPy no está disponible (%s); seguiré con Vosk.", _WHISPER_ERROR or _NUMPY_ERROR)
                else:
                    try:
                        self.set_state("thinking", "Cargando Whisper…")
                        whisper_options = {
                            "n_threads": WHISPER_THREADS,
                            "print_progress": False,
                            "print_realtime": False,
                        }
                        try:
                            import _pywhispercpp
                            whisper_system_info = str(_pywhispercpp.whisper_print_system_info())
                            whisper_gpu_backends = gpu_backend_names(
                                whisper_system_info,
                                Path(_pywhispercpp.__file__).parent,
                            )
                        except (ImportError, OSError, RuntimeError) as gpu_probe_error:
                            whisper_gpu_backends = []
                            log.warning("No pude consultar los backends GPU de Whisper: %s", gpu_probe_error)

                        gpu_result = load_whisper_with_gpu_policy(
                            WhisperCppModel,
                            WHISPER_MODEL_PATH,
                            whisper_options,
                            requested_gpu=WHISPER_USE_GPU,
                            available_backends=whisper_gpu_backends,
                        )
                        self.whisper = gpu_result.model
                        self.whisper_gpu_status = gpu_result.status
                        if gpu_result.using_gpu:
                            log.info(
                                "Whisper.cpp cargado con backend GPU %s. "
                                "El motor no expone telemetría fiable para confirmar cada operación.",
                                ", ".join(whisper_gpu_backends),
                            )
                        elif gpu_result.fallback_reason:
                            log.warning(
                                "Whisper.cpp quedó en CPU. GPU solicitada=%s; backends disponibles=%s. Motivo: %s",
                                WHISPER_USE_GPU,
                                ", ".join(whisper_gpu_backends) or "ninguno",
                                gpu_result.fallback_reason,
                            )
                            self.set_state("thinking", "GPU no disponible para Whisper; usando CPU…")
                        else:
                            if gpu_result.status == "cpu_backend_unavailable":
                                log.info(
                                    "Whisper.cpp cargado en CPU: esta compilación no ofrece backend GPU."
                                )
                            else:
                                log.info("Whisper.cpp cargado en CPU por configuración.")
                        log.info(
                            "Whisper.cpp activo: %s (%s hilos; %s)",
                            WHISPER_MODEL_PATH.name,
                            WHISPER_THREADS,
                            "GPU" if gpu_result.using_gpu else "CPU",
                        )
                    except Exception as whisper_ex:  # noqa: BLE001
                        log.exception("No pude cargar Whisper; usaré Vosk: %s", whisper_ex)
        except Exception as ex:  # noqa: BLE001
            self.booting = False
            log.exception("No pude arrancar")
            self.set_state("idle", f"No pude arrancar: {str(ex)[:140]}")
            return
        if self.shutdown_event.is_set():
            self.booting = False
            return
        self.ready = True
        self.booting = False
        self.audio_loop()

    def _set_level(self, v: float):
        self.level = v

    def _show_subtitle(self, text: str):
        """Subtítulo: lo llama la voz justo cuando empieza a decir cada renglón."""
        self.set_state("speaking", text)

    # ------------------------------------------------------- Interacción
    def on_click(self, _event=None):
        """Mientras piensa o habla: la calla. Si no: empieza/cancela la escucha sin decir 'Sintia'."""
        if not self.ready:
            return
        if self.busy:
            self.stop_everything()
        else:
            self.tap.set()

    def prompt_key(self, invalid: bool = False):
        """Pide la clave en una ventana, la guarda y vuelve a intentar lo que quedó pendiente."""
        if anthropic is None:
            self.set_state("idle", "Para preguntas generales, instala las dependencias de Sintia.")
            return
        from tkinter import simpledialog
        msg = ("La clave de API no funcionó.\nPega una válida (empieza con sk-ant-):" if invalid
               else "No encuentro la clave de API.\nPégala aquí (empieza con sk-ant-):")
        key = (simpledialog.askstring("Sintia · clave de API", msg, show="*", parent=self.root) or "").strip()
        if not key:
            self.retry_text = None
            self.set_state("idle", IDLE_MSG if self.ready else "Cargando…")
            return
        os.environ["ANTHROPIC_API_KEY"] = key
        if not save_key(key):
            log.warning("La clave funciona esta sesión, pero no quedó guardada.")
        if self.ready:
            self.claude = make_client()  # el cliente viejo conservaba la clave anterior
            if self.conversation is not None:
                self.conversation.client = self.claude
            else:
                self.conversation = ClaudeConversation(
                    self.claude,
                    CLAUDE_MODEL,
                    self.history,
                    self.cancel,
                    self.voice.say,
                    self.persist,
                    self.memory_store,
                )
        else:
            self.set_state("idle", "Cargando…")
            self.start_boot()
        text, self.retry_text = self.retry_text, None
        if text:
            self._retry_when_idle(text)

    def _retry_when_idle(self, text: str):
        if self.busy:  # el turno anterior todavía está terminando de hablar
            self.root.after(300, self._retry_when_idle, text)
        else:
            self.start_turn(text)

    def stop_everything(self):
        self.cancel.set()
        if self.voice is not None:
            self.voice.cancel_pending()
        if self.conversation is not None:
            self.conversation.close_active_stream()

    def close(self):
        self.shutdown_event.set()
        self.stop_everything()
        self.root.destroy()

    def toggle_fullscreen(self, _event=None):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)

    def exit_fullscreen(self, _event=None):
        self.fullscreen = False
        self.root.attributes("-fullscreen", False)

    def set_state(self, mode, status=None):
        self.mode = mode
        if status is not None:
            self.status = status

    def transcribe_with_whisper(self, chunks: list[bytes], sample_rate: int, fallback: str = "") -> str:
        """Transcribe una frase completa con Whisper; Vosk queda como respaldo."""
        if self.whisper is None or not chunks:
            return fallback.strip()
        if not self._whisper_lock.acquire(blocking=False):
            log.warning("Whisper sigue ocupado; uso la transcripción Vosk inmediata.")
            return fallback.strip()
        future = concurrent.futures.Future()
        worker = threading.Thread(
            target=_run_whisper_transcription,
            args=(future, self.whisper, chunks, sample_rate),
            daemon=True,
            name="whisper-transcribe",
        )
        previous_mode, previous_status = self.mode, self.status
        self.set_state("thinking", TRANSCRIBE_MSG)
        try:
            worker.start()
        except RuntimeError as ex:
            self._whisper_lock.release()
            if self.mode == "thinking" and self.status == TRANSCRIBE_MSG:
                self.set_state(previous_mode, previous_status)
            log.warning("Whisper no pudo iniciar una nueva tarea: %s", ex)
            return fallback.strip()
        future.add_done_callback(lambda _future: self._whisper_lock.release())
        try:
            try:
                text = future.result(timeout=WHISPER_TIMEOUT)
                return text or fallback.strip()
            except concurrent.futures.TimeoutError:
                log.warning(
                    "Whisper excedió %s s; uso la transcripción Vosk.",
                    WHISPER_TIMEOUT,
                )
                return fallback.strip()
            except Exception as ex:  # noqa: BLE001
                log.warning("Whisper falló; uso la transcripción Vosk: %s", ex)
                return fallback.strip()
        finally:
            if self.mode == "thinking" and self.status == TRANSCRIBE_MSG:
                self.set_state(previous_mode, previous_status)

    # ------------------------------------------- Escucha permanente (hilo)
    def audio_loop(self):
        """Reabre el micrófono si falla o se desconecta."""
        while not self.shutdown_event.is_set():
            try:
                self.mic_session()
            except Exception as ex:  # noqa: BLE001
                if self.shutdown_event.is_set():
                    return
                msg = f"Micrófono: {ex}"
                log.error(msg)
                self.set_state("idle", msg + ". Reintentando…")
                self.shutdown_event.wait(4)

    def mic_session(self):
        dev, info = pick_mic()
        rate = pick_rate(dev, info)
        log.info("Micrófono: [%s] %s a %s Hz", dev, info["name"], rate)

        rec = KaldiRecognizer(self.vosk, rate)
        rec.SetWords(True)
        q: queue.Queue = queue.Queue(maxsize=300)  # 15 s de audio, memoria acotada durante Whisper

        def callback(indata, frames, time_info, status):
            if status:
                log.debug("Estado de captura: %s", status)
            block = bytes(indata)
            try:
                q.put_nowait(block)
            except queue.Full:
                # Conserva el audio más reciente; nunca deja crecer la cola.
                try:
                    q.get_nowait()
                    q.task_done()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(block)
                except queue.Full:
                    pass

        early = False
        pre_roll = deque(maxlen=4)  # 800 ms para no perder el comienzo de una interrupción
        interrupt_audio = []
        interrupt_active = False
        pending_interrupt_command = ""
        loud_frames = 0
        quiet_frames = 0
        max_interrupt_frames = 600  # 30 s, límite duro
        pending_command = ""
        pending_deadline = 0.0
        command_pause = 1.0  # agrupa segmentos separados por pausas naturales
        utterance_audio = []  # audio del segmento actual para la transcripción final Whisper

        def decode_buffer(chunks):
            rec.Reset()
            results = []
            for chunk in chunks:
                if rec.AcceptWaveform(chunk):
                    part = json.loads(rec.Result()).get("text", "").strip()
                    if part:
                        results.append(part)
            tail = json.loads(rec.FinalResult()).get("text", "").strip()
            if tail:
                results.append(tail)
            fallback = " ".join(results).strip()
            rec.Reset()
            return self.transcribe_with_whisper(chunks, rate, fallback)

        with sd.RawInputStream(samplerate=rate, blocksize=int(rate * 0.05), device=dev,
                               dtype="int16", channels=1, callback=callback):
            self.set_state("idle", IDLE_MSG)
            while not self.shutdown_event.is_set():
                if self.tap.is_set():
                    self.tap.clear()
                    if time.time() < self.awake_until:
                        self.awake_until = 0.0
                        pending_command = ""
                        pending_deadline = 0.0
                        rec.Reset()
                        utterance_audio.clear()
                    else:
                        self.awake_until = time.time() + COMMAND_WAIT
                        rec.Reset()
                        utterance_audio.clear()
                        pending_command = ""
                        pending_deadline = 0.0

                if pending_interrupt_command and not self.busy:
                    command = pending_interrupt_command
                    pending_interrupt_command = ""
                    self.start_turn(command)
                    continue

                if pending_command and not self.busy and time.monotonic() >= pending_deadline:
                    command = pending_command.strip()
                    pending_command = ""
                    pending_deadline = 0.0
                    if command:
                        self.start_turn(command)
                        continue

                try:
                    data = q.get(timeout=0.1)
                except queue.Empty:
                    data = None
                if data is None:
                    # Solo se reanuda una orden de interrupción si la transcripción
                    # contiene la palabra de activación («Sintia» o su variante «Sindia»).
                    if pending_interrupt_command and not self.busy:
                        command = pending_interrupt_command
                        pending_interrupt_command = ""
                        self.start_turn(command)
                    continue

                now = time.time()
                level = rms_level(data)
                self.level = level

                if self.busy or interrupt_active:
                    if self.cancel.is_set():
                        continue  # ya se aceptó una orden; espera a que termine la cancelación
                    # Mientras habla, no basta con detectar volumen: primero se transcribe
                    # el fragmento y solo se cancela si contiene «Sintia/Sindia».
                    pre_roll.append(data)
                    if not interrupt_active:
                        if level >= BARGE_IN_THRESHOLD:
                            loud_frames += 1
                        else:
                            loud_frames = max(0, loud_frames - 1)
                        # 250 ms de voz inician una posible orden, pero NO detienen el TTS.
                        if loud_frames >= 5:
                            interrupt_active = True
                            interrupt_audio = list(pre_roll)
                            quiet_frames = 0
                            self.set_state("listening", "Te escucho…")
                    else:
                        interrupt_audio.append(data)
                        if level < BARGE_IN_THRESHOLD * 0.65:
                            quiet_frames += 1
                        else:
                            quiet_frames = 0
                        if len(interrupt_audio) > max_interrupt_frames:
                            interrupt_audio = interrupt_audio[-max_interrupt_frames:]
                        if quiet_frames >= 12 or len(interrupt_audio) >= max_interrupt_frames:
                            phrase = decode_buffer(interrupt_audio)
                            match = WAKE_RE.search(phrase)
                            interrupt_active = False
                            interrupt_audio.clear()
                            pre_roll.clear()
                            loud_frames = quiet_frames = 0
                            if match:
                                command = phrase[match.end():].strip(" ,.;:¿?¡!")
                                if command:
                                    log.info("Orden de interrupción autorizada: %s", phrase)
                                    if command.lower() not in {"para", "detente", "detente por favor", "cállate", "callate"}:
                                        pending_interrupt_command = command
                                    self.stop_everything()
                                else:
                                    self.set_state("speaking", "")
                            else:
                                # Ruido o conversación sin la palabra de activación:
                                # se ignora y Sintia continúa hablando.
                                self.set_state("speaking", "")
                    continue

                if now < self.deaf_until:
                    continue
                if self.reset_rec:
                    self.reset_rec = False
                    rec.Reset()
                    early = False

                awake = now < self.awake_until
                if awake and self.mode == "idle":
                    self.set_state("listening", LISTEN_MSG)
                elif not awake and self.mode == "listening" and not early:
                    self.set_state("idle", IDLE_MSG)

                utterance_audio.append(data)
                if len(utterance_audio) > 600:  # máximo 30 s por segmento
                    utterance_audio = utterance_audio[-600:]

                if rec.AcceptWaveform(data):
                    vosk_text = json.loads(rec.Result()).get("text", "").strip()
                    audio_segment = utterance_audio
                    utterance_audio = []
                    text = self.transcribe_with_whisper(audio_segment, rate, vosk_text)
                    early = False
                    if not text and not vosk_text:
                        continue
                    log.debug("Vosk: %s | transcripción final: %s", vosk_text, text)
                    match = WAKE_RE.search(text)
                    vosk_wake = WAKE_RE.search(vosk_text)
                    if match or vosk_wake:
                        if match:
                            command = text[match.end():].strip(" ,.;:¿?¡!")
                        else:
                            # Vosk detectó la palabra de activación aunque Whisper no la escribiera.
                            command = text.strip()
                        self.awake_until = time.time() + COMMAND_WAIT
                        if not command:
                            self.set_state("listening", LISTEN_MSG)
                            continue
                    elif awake:
                        command = text.strip()
                    else:
                        continue
                    # No descartes respuestas cortas como «sí», «no» o «ya».
                    if command:
                        pending_command = f"{pending_command} {command}".strip()
                        pending_deadline = time.monotonic() + command_pause
                        self.set_state("listening", LISTEN_MSG)
                else:
                    partial = json.loads(rec.PartialResult()).get("partial", "")
                    if partial and (WAKE_RE.search(partial) or awake):
                        early = True
                        if pending_command:
                            pending_deadline = time.monotonic() + command_pause
                        self.set_state("listening", LISTEN_MSG)

    # ------------------------------------------------ Un turno completo
    def start_turn(self, text: str):
        """Lanza el turno en otro hilo para que el micrófono no se quede sin atender."""
        self.busy = True
        self.cancel.clear()
        threading.Thread(target=self.run_turn, args=(text,), daemon=True, name="turn").start()

    def run_turn(self, text: str):
        ok = True
        status_after = IDLE_MSG
        try:
            self.set_state("thinking", f"“{text}”")
            if FORGET_RE.search(text):
                self.history.clear()
                self.memory_store.clear()
                self.persist()
                self.say_fixed("Listo, empecemos de cero.")
            else:
                esp32_command = parse_esp32_command(text, self.esp32.devices)
                if esp32_command is not None:
                    if esp32_command.response:
                        self.say_fixed(esp32_command.response)
                    elif esp32_command.device is not None and not self.cancel.is_set():
                        self.esp32.control_device(
                            esp32_command.device.device_id,
                            esp32_command.action,
                        )
                        if not self.cancel.is_set():
                            verb = "activé" if esp32_command.action == "turn_on" else "desactivé"
                            self.say_fixed(f"Listo, {verb} {esp32_command.device.name}.")
                else:
                    light_command = parse_light_command(text, self.smart_home.devices)
                    if light_command is not None:
                        if light_command.response:
                            self.say_fixed(light_command.response)
                        elif light_command.device is not None and not self.cancel.is_set():
                            self.smart_home.control_light(
                                light_command.device.entity_id,
                                light_command.action,
                            )
                            if not self.cancel.is_set():
                                verb = "encendí" if light_command.action == "turn_on" else "apagué"
                                self.say_fixed(f"Listo, {verb} {light_command.device.name}.")
                    elif anthropic is None:
                        ok = False
                        status_after = "Falta la dependencia Anthropic; los controles locales siguen disponibles."
                        self.say_fixed(status_after)
                    elif not os.environ.get("ANTHROPIC_API_KEY"):
                        ok = False
                        status_after = "Para responder preguntas generales necesito una clave de Anthropic."
                        self.retry_text = text
                        self.want_key = "missing"
                    else:
                        answer = self.stream_answer(text)
                        if not answer and not self.cancel.is_set():
                            self.say_fixed("Perdón, no supe qué responder.")
        except Esp32Error as ex:
            if not self.cancel.is_set():
                ok = False
                status_after = str(ex)
                log.warning("No pude controlar el ESP32: %s", ex)
                self.say_fixed(status_after)
        except HomeAssistantError as ex:
            if not self.cancel.is_set():
                ok = False
                status_after = str(ex)
                log.warning("No pude controlar la luz: %s", ex)
                self.say_fixed(status_after)
        except Exception as ex:  # noqa: BLE001
            if not self.cancel.is_set():  # si fue por un toque para callarla, no es un error
                ok = False
                status_after = friendly_error(ex)
                if anthropic is not None and isinstance(ex, anthropic.AuthenticationError):
                    self.retry_text = text
                    self.want_key = "invalid"
                log.error("Error en el turno: %s", ex, exc_info=DEBUG)
                self.say_fixed(status_after)
        finally:
            self.voice.wait()
            self.level = 0.0
            self.cancel.clear()
            self.set_state("idle", status_after)
            now = time.time()
            self.deaf_until = now + 0.5   # que se apague el eco de su propia voz
            self.reset_rec = True         # ...y que Vosk olvide lo que se coló
            self.awake_until = now + FOLLOWUP_SECONDS if ok and FOLLOWUP_SECONDS > 0 else 0.0
            self.busy = False

    def say_fixed(self, text: str):
        self.voice.say(text)

    def persist(self):
        if REMEMBER:
            save_history(self.history)

    # ----------------------------------------------------------- Cerebro
    def stream_answer(self, text: str) -> str:
        if self.conversation is None:
            if anthropic is None or not os.environ.get("ANTHROPIC_API_KEY"):
                raise RuntimeError("Configura la clave de Anthropic para usar la conversación.")
            if self.claude is None:
                self.claude = make_client()
            self.conversation = ClaudeConversation(
                self.claude,
                CLAUDE_MODEL,
                self.history,
                self.cancel,
                self.voice.say,
                self.persist,
                self.memory_store,
            )
        return self.conversation.stream_answer(text)



# ------------------------------------------------------------------ Doctor
def run_doctor(ping: bool = False) -> int:
    """Revisa uno por uno lo que Sintia necesita. Devuelve 0 si no hay nada roto."""
    # Windows puede iniciar Python con CP1252 aunque el diagnóstico incluya Unicode.
    # Reconfigurar ambos flujos evita que un símbolo de estado cierre --doctor.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    fails = 0

    def row(state: str, label: str, detail: str = ""):
        nonlocal fails
        mark = {"ok": "[OK]", "warn": "[WARN]", "fail": "[ERROR]"}[state]
        fails += state == "fail"
        print(f"  {mark} {label}" + (f" — {detail}" if detail else ""))

    print(f"Sintia {APP_VERSION} · diagnóstico (Python {platform.python_version()}, {APP_DIR})\n")

    row("ok" if sys.prefix != sys.base_prefix else "warn", "Entorno virtual",
        sys.prefix if sys.prefix != sys.base_prefix else "no estás en el venv: usa ./venv/bin/python sintia.py")

    if tk is None:
        row("fail", "tkinter", f"{_TK_ERROR} → instala Tcl/Tk (en Windows, reinstala Python con Tcl/Tk)")
    else:
        row("ok", "tkinter")

    # Audio
    if sd is None:
        row("fail", "sounddevice", f"{_SD_ERROR} → revisa PortAudio/controladores de audio del sistema")
    else:
        row("ok", "sounddevice")
        try:
            dev, info = pick_mic()
            row("ok", "Micrófono", f"[{dev}] {info['name']} a {pick_rate(dev, info)} Hz")
        except Exception as ex:  # noqa: BLE001
            row("fail", "Micrófono", str(ex))
        working, opened = None, False
        for dev in out_candidates():
            try:
                s_ = sd.RawOutputStream(samplerate=22050, channels=1, dtype="int16", device=dev)
                s_.start()
                s_.close()
                working, opened = dev, True
                break
            except Exception:  # noqa: BLE001
                continue
        if opened:
            row("ok", "Salida de audio", f"[{working}] " + sd.query_devices(working, kind="output")["name"])
        else:
            player = next((c for c in ("paplay", "pw-play", "aplay") if shutil.which(c)), None)
            if os.name == "nt":
                row("warn", "Salida de audio", "sounddevice no abre ninguna; usaré winsound")
            elif player:
                row("warn", "Salida de audio", f"sounddevice no abre ninguna; usaré {player}")
            else:
                row("fail", "Salida de audio", "instala un reproductor ALSA/PulseAudio compatible")

    gpu_devices = gpu_inventory()
    if gpu_devices:
        row("ok", "GPU detectada", ", ".join(gpu_devices))
    else:
        row("warn", "GPU", "el sistema no reportó ningún adaptador gráfico")
    if WhisperCppModel is not None:
        try:
            import _pywhispercpp
            gpu_backends = gpu_backend_names(
                str(_pywhispercpp.whisper_print_system_info()),
                Path(_pywhispercpp.__file__).parent,
            )
        except (ImportError, OSError, RuntimeError) as ex:
            row("warn", "Backend GPU de Whisper", f"no pude consultar el motor: {ex}")
        else:
            if gpu_backends:
                row("ok", "Backend GPU compilado en Whisper", ", ".join(gpu_backends) + "; inicialización pendiente de comprobar al cargar el modelo")
            else:
                row(
                    "warn",
                    "Backend GPU compilado en Whisper",
                    "esta compilación de pywhispercpp es CPU-only; detectar una GPU no significa que Whisper pueda usarla",
                )

    # Reconocimiento de voz
    if Model is None:
        row("fail", "vosk", f"{_VOSK_ERROR} → ejecuta setup.sh o setup.ps1")
    else:
        row("ok", "vosk")
    if (VOSK_MODEL_DIR / "am" / "final.mdl").is_file():
        row("ok", "Modelo Vosk (detección/respaldo)", str(VOSK_MODEL_DIR))
    else:
        row("fail", "Modelo Vosk", f"no está o está incompleto en {VOSK_MODEL_DIR} → ejecuta el instalador de tu sistema")
    if WHISPER_MODEL_PATH:
        if WHISPER_MODEL_PATH.is_file() and WhisperCppModel is not None and np is not None:
            gpu_mode = (
                "GPU solicitada" if WHISPER_USE_GPU is True
                else "CPU forzada" if WHISPER_USE_GPU is False
                else "selección automática"
            )
            row(
                "ok",
                "Whisper.cpp",
                f"{WHISPER_MODEL_PATH.name}; {WHISPER_THREADS} hilos; preferencia: {gpu_mode}. "
                "El uso GPU real solo se evalúa al cargar el modelo.",
            )
        elif not WHISPER_MODEL_PATH.is_file():
            row("warn", "Whisper.cpp", f"modelo no encontrado: {WHISPER_MODEL_PATH}; Sintia usará Vosk")
        else:
            row("warn", "Whisper.cpp", f"dependencia no disponible: {_WHISPER_ERROR or _NUMPY_ERROR}; Sintia usará Vosk")
    else:
        row("ok", "Motor de transcripción", "Vosk (modo predeterminado; no se seleccionó Whisper)")

    # Voz de salida
    piper_ok = False
    if PIPER_MODEL and PIPER_MODEL.exists():
        try:
            from piper import PiperVoice
            PiperVoice.load(PIPER_MODEL)
            piper_ok = True
            row("ok", "Voz Piper", PIPER_MODEL.name)
        except Exception as ex:  # noqa: BLE001
            row("warn", "Voz Piper", f"no carga: {ex}")
    else:
        row("warn", "Voz Piper", "sin modelo .onnx; ejecuta el instalador para descargar Piper")
    if shutil.which("espeak-ng"):
        row("ok", "espeak-ng", "respaldo de voz")
    else:
        try:
            import pyttsx3  # noqa: F401
            system_tts_ok = True
        except ImportError:
            system_tts_ok = False
        row("ok" if piper_ok or system_tts_ok else "fail", "Motor de voz alternativo",
            "pyttsx3 disponible" if system_tts_ok else "instala pyttsx3 o espeak-ng")

    # Claude
    if anthropic is None:
        row("warn", "anthropic", f"no está instalado ({_ANTHROPIC_ERROR}); no habrá respuestas generales")
    else:
        row("ok", "anthropic", f"modelo {CLAUDE_MODEL}")
    if os.environ.get("ANTHROPIC_API_KEY"):
        row("ok", "ANTHROPIC_API_KEY", "definida")
    else:
        row("warn", "ANTHROPIC_API_KEY", f"no configurada; necesaria solo para respuestas generales ({ENV_FILE})")
    if ENV_FILE.exists():
        mode = ENV_FILE.stat().st_mode & 0o777
        if os.name == "nt":
            row("ok", "Archivo de configuración", str(ENV_FILE))
        elif mode & 0o077:
            row("warn", "Permisos del archivo env", f"{oct(mode)}: otros usuarios pueden leer tu clave → chmod 600 {ENV_FILE}")
        else:
            row("ok", "Permisos del archivo env", oct(mode))
    try:
        socket.create_connection(("api.anthropic.com", 443), timeout=4).close()
        row("ok", "Internet", "api.anthropic.com responde")
    except OSError:
        row("warn", "Internet", "sin conexión: las respuestas generales de Claude no estarán disponibles")

    if ping and anthropic is not None and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            kw = {"default_headers": {"anthropic-workspace-id": WORKSPACE_ID}} if WORKSPACE_ID else {}
            r = anthropic.Anthropic(timeout=20.0, max_retries=0, **kw).messages.create(
                model=CLAUDE_MODEL, max_tokens=16, messages=[{"role": "user", "content": "Responde solo: listo"}])
            txt = "".join(b.text for b in r.content if b.type == "text").strip()
            row("ok", "Llamada de prueba a Claude", txt)
        except Exception as ex:  # noqa: BLE001
            row("fail", "Llamada de prueba a Claude", friendly_error(ex))

    print("\n" + ("Todo listo." if not fails else f"{fails} problema(s) por resolver."))
    return 1 if fails else 0


def _report_tk_callback_exception(exc_type, exc_value, exc_tb):
    log.error("Error en un evento de la interfaz", exc_info=(exc_type, exc_value, exc_tb))


def main():
    ap = argparse.ArgumentParser(description="Sintia: asistente de voz con bolita.")
    ap.add_argument("--doctor", action="store_true", help="revisa qué falta instalar o configurar")
    ap.add_argument("--ping", action="store_true", help="como --doctor, y prueba la clave con una llamada mínima")
    args = ap.parse_args()

    configure_logging()
    if args.doctor or args.ping:
        sys.exit(run_doctor(ping=args.ping))

    if tk is None:
        hint = "Reinstala Python incluyendo Tcl/Tk" if os.name == "nt" else "instala el paquete python3-tk de tu distribución"
        sys.exit(f"Falta tkinter ({_TK_ERROR}). {hint}.")
    root = None
    lock_file = None
    try:
        root = tk.Tk()
        root.withdraw()
        lock_file = acquire_instance_lock(DATA_DIR / "sintia.lock")
        if lock_file is None:
            from tkinter import messagebox
            messagebox.showinfo(
                "Sintia ya está abierta",
                "Ya hay una instancia de Sintia en ejecución. Usa la ventana existente.",
                parent=root,
            )
            return 0
        root.report_callback_exception = _report_tk_callback_exception
        root.deiconify()
        SintiaApp(root)
        root.mainloop()
        return 0
    except Exception as ex:  # noqa: BLE001
        log.exception("No pude iniciar Sintia")
        if root is not None:
            from tkinter import messagebox
            messagebox.showerror(
                "No se pudo iniciar Sintia",
                f"{ex}\n\nRegistro de errores: {LOG_FILE}",
                parent=root,
            )
        return 1
    finally:
        if lock_file is not None:
            lock_file.close()
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
