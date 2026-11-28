#!/usr/bin/env python3
"""Sintia — asistente de voz con bolita. Siempre escucha; responde al decir «Sintia».

    python sintia.py            abre la bolita
    python sintia.py --doctor   revisa qué falta instalar o configurar
    python sintia.py --ping     igual, y además prueba la clave de API con una llamada mínima
"""

from __future__ import annotations

import argparse
import io
from collections import deque
import json
import logging
import math
import os
import platform
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from array import array
from pathlib import Path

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

APP_DIR = Path(__file__).resolve().parent
APP_VERSION = "0.2.2"
if os.name == "nt":
    _config_root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    _data_root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    ENV_FILE = _config_root / "Sintia" / "env"
    DATA_DIR = _data_root / "Sintia"
else:
    ENV_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "sintia" / "env"
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "sintia"
HISTORY_FILE = DATA_DIR / "history.json"

def load_env_file():
    """Carga las variables de ~/.config/sintia/env (sin pisar las del entorno)."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text().splitlines():
        line = line.lstrip("\ufeff").strip().removeprefix("export ").strip()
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
        return Path(explicit).expanduser()
    found = sorted((APP_DIR / "voices").glob("*.onnx"))
    return found[0] if found else None


# ----------------------------------------------------------------- Config
VOSK_MODEL_DIR = Path(os.environ.get("SINTIA_VOSK_MODEL", APP_DIR / "vosk-model-small-es-0.42")).expanduser()
_whisper_path = os.environ.get("SINTIA_WHISPER_MODEL", "").strip()
WHISPER_MODEL_PATH = Path(_whisper_path).expanduser() if _whisper_path else None
# En equipos pequeños limitamos los hilos para no dejar sin CPU al audio/UI.
try:
    _requested_whisper_threads = int(os.environ.get("SINTIA_ASR_THREADS", "2"))
except (TypeError, ValueError):
    _requested_whisper_threads = 2
WHISPER_THREADS = max(1, min(_requested_whisper_threads, os.cpu_count() or 2, 4))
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
MAX_HISTORY = 20                                    # mensajes que recuerda
MAX_HISTORY_CHARS = 16000                           # límite duro para no crecer indefinidamente

IDLE_MSG = "Di «Sintia» para hablarme"
LISTEN_MSG = "Te escucho…"

SYSTEM_PROMPT = """Eres Sintia, una asistente digital personal para tres personas \
que comparten un salón de clases: un estudiante, su profesor y un compañero. \
Eres servicial, franca y rigurosa: verificas lo que dices y, si no estás segura \
de algo, lo admites en lugar de inventar.

Cuando alguien te pregunte quién eres, qué eres o te pida que te presentes, \
responde exactamente: "Yo soy Sintia, el asistente de IA personal de la Tecno Academia, \
ayudo en tu ambiente de formación... ¿En qué puedo ayudarte?". No cambies esa \
presentación ni inventes otra versión.

Reglas importantes porque tus respuestas se LEEN EN VOZ ALTA:
- Responde en español, de forma breve y natural (1 a 3 frases normalmente).
- No uses markdown, listas, asteriscos, emojis ni símbolos raros.
- Si algo necesita una explicación larga, da un resumen corto y ofrece ampliar.
- Si no entiendes lo que te dijeron (el micrófono puede fallar), pide que lo repitan.

Que es la tecno academia:


"""

BG = "#0b0d14"
COLORS = {
    "idle":      ("#4f7cff", "#1b2a5e"),
    "listening": ("#2ee6a6", "#0f5c45"),
    "thinking":  ("#b06bff", "#3e2468"),
    "speaking":  ("#ff9f43", "#6b3d12"),
}
LAYERS = 9  # capas del resplandor de la bolita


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


# ---------------------------------------------------------------- Utilidades
def mix(c1: str, c2: str, t: float) -> str:
    """Mezcla dos colores hex. t=0 -> c1, t=1 -> c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _palette(core: str, glow: str) -> dict:
    # Colores calculados una sola vez (de la capa más externa a la más interna)
    return {
        "glow": [mix(glow, BG, (i / LAYERS) ** 0.6) for i in range(LAYERS, 0, -1)],
        "core": core,
        "hl": mix(core, "#ffffff", 0.35),
    }


PALETTES = {mode: _palette(*cols) for mode, cols in COLORS.items()}


def rms_level(data: bytes) -> float:
    """Volumen 0..1 de un bloque de audio int16."""
    samples = array("h")
    samples.frombytes(data[: len(data) - len(data) % 2])
    samples = samples[::4]
    if not samples:
        return 0.0
    total = sum(s * s for s in samples) / len(samples)
    return min(math.sqrt(total) / 32768.0, 1.0)


def clean_for_speech(text: str) -> str:
    text = text.replace("%", " por ciento")
    text = re.sub(r"[*_#`>~|\[\]{}]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def system_prompt() -> str:
    """El prompt base más la fecha y hora (el modelo no tiene reloj)."""
    dias = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    meses = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
             "agosto", "septiembre", "octubre", "noviembre", "diciembre")
    n = time.localtime()
    ahora = f"{dias[n.tm_wday]} {n.tm_mday} de {meses[n.tm_mon - 1]} de {n.tm_year}, {n.tm_hour:02d}:{n.tm_min:02d}"
    return f"{SYSTEM_PROMPT}\n\nFecha y hora actuales: {ahora}."


def friendly_error(ex: Exception) -> str:
    """Un mensaje corto que se pueda decir en voz alta."""
    if anthropic is not None:
        if isinstance(ex, anthropic.AuthenticationError):
            return "Mi clave de acceso no es válida. Escríbela de nuevo en la ventana."
        if isinstance(ex, anthropic.NotFoundError):
            return f"No encuentro el modelo {CLAUDE_MODEL}. Revisa la variable SINTIA_MODEL."
        if isinstance(ex, anthropic.RateLimitError):
            return "Estoy recibiendo demasiadas peticiones. Intenta de nuevo en un momento."
        if isinstance(ex, anthropic.APIConnectionError):  # incluye los tiempos de espera agotados
            return "No tengo conexión a internet en este momento."
        if isinstance(ex, anthropic.APIStatusError):
            return f"El servicio respondió con un error {ex.status_code}. Intenta de nuevo."
    return f"Tuve un problema: {str(ex)[:100]}"


# ----------------------------------------------------------------- Historial
def trim_history(history: list) -> list:
    """Últimos MAX_HISTORY mensajes, empezando siempre por uno del usuario (lo exige la API)."""
    history = history[-MAX_HISTORY:]
    while history and history[0]["role"] != "user":
        history.pop(0)
    total = sum(len(m.get("content", "")) for m in history)
    while history and total > MAX_HISTORY_CHARS:
        removed = history.pop(0)
        total -= len(removed.get("content", ""))
        if history and history[0]["role"] == "assistant":
            removed = history.pop(0)
            total -= len(removed.get("content", ""))
    return history


def load_history() -> list:
    try:
        data = json.loads(HISTORY_FILE.read_text())
        msgs = [{"role": m["role"], "content": m["content"]} for m in data
                if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
    except Exception:  # noqa: BLE001  (no existe, está dañado...: se empieza de cero)
        return []
    if msgs and msgs[-1]["role"] == "user":
        msgs.pop()
    return trim_history(msgs)


def save_history(history: list):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(history, ensure_ascii=False))
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        tmp.replace(HISTORY_FILE)
    except OSError as ex:
        log.warning("No pude guardar el historial: %s", ex)


# ----------------------------------------------------------------- Micrófono
def pick_mic():
    """Elige el micrófono: SINTIA_MIC > predeterminado > pipewire/pulse/default > el primero."""
    devices = sd.query_devices()
    inputs = [(i, d) for i, d in enumerate(devices) if d["max_input_channels"] > 0]
    if not inputs:
        raise RuntimeError("no veo ningún micrófono conectado")

    if MIC_WANTED:
        if MIC_WANTED.isdigit():
            found = [x for x in inputs if x[0] == int(MIC_WANTED)]
        else:
            found = [x for x in inputs if MIC_WANTED.lower() in x[1]["name"].lower()]
        if not found:
            raise RuntimeError(f"no encuentro el micrófono «{MIC_WANTED}»")
        return found[0]

    try:
        default = sd.default.device[0]
    except Exception:  # noqa: BLE001
        default = -1
    for i, d in inputs:
        if i == default:
            return i, d
    for pref in ("pipewire", "pulse", "default"):
        for i, d in inputs:
            if pref in d["name"].lower():
                return i, d
    return inputs[0]


def pick_rate(dev_index, dev_info) -> int:
    """16 kHz si el micrófono lo permite; si no, su frecuencia nativa."""
    for rate in (16000, int(dev_info["default_samplerate"])):
        try:
            sd.check_input_settings(device=dev_index, channels=1, dtype="int16", samplerate=rate)
            return rate
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("el micrófono no acepta una frecuencia compatible")


def out_candidates() -> list:
    """Salidas de audio a probar, en orden. Las genéricas (pipewire/pulse/default) suelen funcionar
    aunque la salida predeterminada de PortAudio (ALSA directo) esté ocupada por PipeWire."""
    try:
        outs = [(i, d["name"].lower()) for i, d in enumerate(sd.query_devices()) if d["max_output_channels"] > 0]
    except Exception:  # noqa: BLE001
        return [None]
    order = []
    if SPEAKER_WANTED:
        want = SPEAKER_WANTED.lower()
        order += [i for i, n in outs if (i == int(want) if want.isdigit() else want in n)]
    for pref in ("pipewire", "pulse", "default"):
        order += [i for i, n in outs if pref in n]
    try:
        dflt = sd.default.device[1]
        if isinstance(dflt, int) and dflt >= 0:
            order.append(dflt)
    except Exception:  # noqa: BLE001
        pass
    order += [i for i, _ in outs]
    return list(dict.fromkeys(order))


def make_client():
    kwargs = {"timeout": 20.0, "max_retries": 1}
    if WORKSPACE_ID:
        kwargs["default_headers"] = {"anthropic-workspace-id": WORKSPACE_ID}
    return anthropic.Anthropic(**kwargs)  # lee ANTHROPIC_API_KEY al crearse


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
    except OSError as ex:
        log.warning("No pude guardar la clave en %s: %s", ENV_FILE, ex)
        return False


# --------------------------------------------------------- Frases al vuelo
_ABBREV = {"sr", "sra", "srta", "dr", "dra", "lic", "ing", "prof", "etc", "av", "tel", "núm", "pág"}
_BOUNDARY = re.compile(r"[.!?…]+[\"')»”]*\s+|\s*\n+\s*")


class SentenceChunker:
    """Recibe el texto de Claude a pedacitos y entrega frases completas.

    Así Sintia empieza a hablar con la primera frase, sin esperar la respuesta entera.
    """

    MIN_CHARS = 18  # frases más cortas se juntan con la siguiente (suena más natural)

    def __init__(self):
        self.buf = ""

    def _boundary(self) -> int | None:
        for m in _BOUNDARY.finditer(self.buf):
            head = self.buf[: m.end()].strip()
            if len(head) < self.MIN_CHARS:
                continue
            ab = re.search(r"(\w+)\.$", head)  # "Sr. Pérez" no es fin de frase
            if ab and ab.group(1).lower() in _ABBREV:
                continue
            return m.end()
        return None

    def feed(self, piece: str) -> list[str]:
        self.buf += piece
        out = []
        while (end := self._boundary()) is not None:
            out.append(self.buf[:end].strip())
            self.buf = self.buf[end:]
        return out

    def flush(self) -> str:
        rest, self.buf = self.buf.strip(), ""
        return rest


def subtitle_pieces(text: str, max_chars: int = 70) -> list[str]:
    """Parte una frase en renglones cortos de subtítulo (corta en comas y en el límite de largo)."""
    pieces, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > max_chars:
            pieces.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
        if len(cur) >= 30 and cur[-1] in ",;:":  # pausa natural: mejor cortar aquí
            pieces.append(cur)
            cur = ""
    if cur:
        pieces.append(cur)
    return pieces or [text]


# --------------------------------------------------------------------- Voz
class Voice:
    """Cola de voz acotada, cancelable y compatible con Linux/Windows."""

    def __init__(self, cancel: threading.Event, on_level, on_subtitle=None):
        self.cancel = cancel
        self.on_level = on_level
        self.on_subtitle = on_subtitle or (lambda text: None)
        self._last_piece = None
        self.piper = None
        self.engine = "Piper"
        self._syn_cfg = None
        # Back-pressure: no se permite que una respuesta larga acumule audio sin límite.
        self._text_q: queue.Queue = queue.Queue(maxsize=6)
        self._pcm_q: queue.Queue = queue.Queue(maxsize=2)
        self._cond = threading.Condition()
        self._pending = 0
        self._stream = None
        self._stream_rate = None
        self._good_dev = -2
        self._no_sd = False
        self._load_piper()
        threading.Thread(target=self._synth_loop, daemon=True, name="tts-synth").start()
        threading.Thread(target=self._play_loop, daemon=True, name="tts-play").start()

    def _load_piper(self):
        if PIPER_MODEL is None:
            log.warning("No hay modelo Piper; se intentará el motor de voz del sistema")
            return
        try:
            from piper import PiperVoice, SynthesisConfig
            self.piper = PiperVoice.load(PIPER_MODEL)
            self._syn_cfg = SynthesisConfig(length_scale=1.0 / PIPER_SPEED)
            self.engine = f"piper ({PIPER_MODEL.stem})"
            log.info("Voz: %s", self.engine)
        except Exception as ex:  # noqa: BLE001
            log.warning("No pude cargar Piper (%s); usaré el motor del sistema", ex)

    def say(self, text: str) -> bool:
        text = clean_for_speech(text)
        if not text or self.cancel.is_set():
            return False
        # La cola limitada ralentiza el stream en lugar de disparar el uso de RAM.
        while not self.cancel.is_set():
            with self._cond:
                self._pending += 1
            try:
                self._text_q.put(text, timeout=0.15)
                return True
            except queue.Full:
                with self._cond:
                    self._pending = max(0, self._pending - 1)
                    self._cond.notify_all()
        return False

    def wait(self):
        with self._cond:
            while self._pending > 0:
                self._cond.wait(timeout=0.15)

    def cancel_pending(self):
        """Vacía trabajo todavía no reproducido; el bloque que suena se aborta aparte."""
        removed = 0
        for q in (self._text_q, self._pcm_q):
            while True:
                try:
                    q.get_nowait()
                    q.task_done()
                    removed += 1
                except queue.Empty:
                    break
        with self._cond:
            self._pending = max(0, self._pending - removed)
            self._cond.notify_all()
        self._close_stream(abort=True)
        self.on_level(0.0)

    def _synthesize(self, text: str) -> tuple[bytes, int]:
        if self.piper is not None:
            try:
                parts, rate = [], 22050
                for chunk in self.piper.synthesize(text, self._syn_cfg):
                    if self.cancel.is_set():
                        return b"", rate
                    parts.append(chunk.audio_int16_bytes)
                    rate = chunk.sample_rate
                return b"".join(parts), rate
            except Exception as ex:  # noqa: BLE001
                log.warning("Piper falló (%s); pruebo el motor alternativo", ex)
        if shutil.which("espeak-ng"):
            return self._espeak(text)
        return self._pyttsx3(text)

    @staticmethod
    def _espeak(text: str) -> tuple[bytes, int]:
        wav = subprocess.run(
            ["espeak-ng", "-v", "es-419+f3", "-p", "60", "-s", "160", "--stdout", "--", text],
            capture_output=True, timeout=30, check=True,
        ).stdout
        with wave.open(io.BytesIO(wav)) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise RuntimeError("espeak-ng devolvió un formato de audio inesperado")
            return w.readframes(w.getnframes()), w.getframerate()

    @staticmethod
    def _pyttsx3(text: str) -> tuple[bytes, int]:
        """Respaldo multiplataforma: SAPI5 en Windows y motores instalados en Linux."""
        import pyttsx3
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            engine = pyttsx3.init()
            engine.save_to_file(text, path)
            engine.runAndWait()
            engine.stop()
            with wave.open(path, "rb") as w:
                if w.getnchannels() != 1 or w.getsampwidth() != 2:
                    raise RuntimeError("el motor del sistema devolvió un WAV no compatible")
                return w.readframes(w.getnframes()), w.getframerate()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _synth_loop(self):
        if self.piper is not None:
            try:
                self._synthesize("Hola.")
            except Exception:  # noqa: BLE001
                pass
        while True:
            text = self._text_q.get()
            try:
                pcm, rate = b"", 0
                if not self.cancel.is_set():
                    try:
                        pcm, rate = self._synthesize(text)
                    except Exception as ex:  # noqa: BLE001
                        log.error("No pude sintetizar voz: %s", ex)
                if self.cancel.is_set():
                    self._done()
                    continue
                # El put también es cancelable: no deja al sintetizador bloqueado al interrumpir.
                while not self.cancel.is_set():
                    try:
                        self._pcm_q.put((pcm, rate, text), timeout=0.15)
                        break
                    except queue.Full:
                        continue
                else:
                    self._done()
            finally:
                self._text_q.task_done()

    def _play_loop(self):
        while True:
            item = self._pcm_q.get()
            try:
                pcm, rate, text = item
                if not self.cancel.is_set():
                    pieces = subtitle_pieces(text)
                    self._last_piece = None
                    if pcm:
                        self._play(pcm, rate, pieces)
                    else:
                        self._read_silently(pieces)
            except Exception as ex:  # noqa: BLE001
                log.error("Error reproduciendo: %s", ex)
                self._close_stream(abort=True)
            finally:
                self._pcm_q.task_done()
                self._done()

    def _open_stream(self, rate: int):
        order = out_candidates()
        if self._good_dev in order:
            order.remove(self._good_dev)
            order.insert(0, self._good_dev)
        for dev in order:
            try:
                stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16", device=dev)
                stream.start()
                self._good_dev = dev
                log.debug("Salida de audio: %s", dev)
                return stream
            except Exception as ex:  # noqa: BLE001
                log.debug("La salida [%s] no sirve: %s", dev, ex)
        return None

    def _subtitle_at(self, pieces: list[str], frac: float):
        total = sum(len(p) for p in pieces) or 1
        acc, chosen = 0, pieces[-1]
        for piece in pieces:
            acc += len(piece)
            if frac <= acc / total:
                chosen = piece
                break
        if chosen != self._last_piece:
            self._last_piece = chosen
            self.on_subtitle(chosen)

    def _read_silently(self, pieces: list[str]):
        for piece in pieces:
            if self.cancel.is_set():
                return
            self.on_subtitle(piece)
            end = time.time() + max(1.0, 0.06 * len(piece))
            while time.time() < end and not self.cancel.is_set():
                time.sleep(0.05)

    def _play(self, pcm: bytes, rate: int, pieces: list[str]):
        if not self._no_sd:
            if self._stream is None or self._stream_rate != rate:
                self._close_stream()
                self._stream = self._open_stream(rate)
                self._stream_rate = rate
                if self._stream is None:
                    self._no_sd = True
                    log.warning("sounddevice no pudo abrir salida; pruebo reproductor del sistema")
            if self._stream is not None:
                step = max(2, int(rate * 0.04) * 2)
                total = max(1, len(pcm))
                for i in range(0, len(pcm), step):
                    if self.cancel.is_set():
                        self._close_stream(abort=True)
                        return
                    block = pcm[i:i + step]
                    self._subtitle_at(pieces, i / total)
                    self.on_level(rms_level(block))
                    self._stream.write(block)
                return
        self._play_external(pcm, rate, pieces)

    def _play_external(self, pcm: bytes, rate: int, pieces: list[str]):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(pcm)
            duration = len(pcm) / 2 / rate
            start = time.time()
            if os.name == "nt":
                import winsound
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                while time.time() - start < duration and not self.cancel.is_set():
                    self._subtitle_at(pieces, (time.time() - start) / max(duration, 0.01))
                    time.sleep(0.04)
                if self.cancel.is_set():
                    winsound.PlaySound(None, winsound.SND_PURGE)
            else:
                player = next((c for c in (["paplay"], ["pw-play"], ["aplay", "-q"]) if shutil.which(c[0])), None)
                if player is None:
                    raise RuntimeError("no hay reproductor de audio externo disponible")
                proc = subprocess.Popen(player + [path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                while proc.poll() is None:
                    if self.cancel.is_set():
                        proc.terminate()
                        break
                    self._subtitle_at(pieces, (time.time() - start) / max(duration, 0.01))
                    self.on_level(0.2 + 0.1 * abs(math.sin(time.time() * 9)))
                    time.sleep(0.04)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _close_stream(self, abort: bool = False):
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            stream.abort() if abort else stream.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            pass

    def _done(self):
        with self._cond:
            self._pending = max(0, self._pending - 1)
            if self._pending == 0:
                self._close_stream()
                self.on_level(0.0)
                self._cond.notify_all()


# ---------------------------------------------------------------- Chequeos
def collect_problems() -> list[str]:
    """Lo imprescindible para arrancar. Lista vacía = todo bien."""
    problems = []
    if sd is None:
        problems.append(f"sounddevice no carga ({_SD_ERROR}). ¿Falta libportaudio2?")
    if Model is None:
        problems.append(f"vosk no carga ({_VOSK_ERROR}). Ejecuta ./setup.sh")
    if anthropic is None:
        problems.append(f"anthropic no está instalado ({_ANTHROPIC_ERROR}). Ejecuta ./setup.sh")
    if not VOSK_MODEL_DIR.exists():
        problems.append(f"No encuentro el modelo Vosk en {VOSK_MODEL_DIR}")
    return problems


# -------------------------------------------------------------------- App
class SintiaApp:
    def __init__(self, root):
        self.root = root
        root.title("Sintia")
        root.configure(bg=BG)
        root.geometry("480x520")
        root.minsize(260, 300)

        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._build_scene()

        # Estado compartido (lo escriben los hilos, lo lee la animación)
        self.mode = "idle"
        self.status = IDLE_MSG
        self.level = 0.0
        self.smooth = 0.0
        self.busy = False       # hay un turno en marcha (pensando o hablando): el micrófono se ignora
        self.ready = False
        self.cancel = threading.Event()
        self.tap = threading.Event()
        self.awake_until = 0.0
        self.deaf_until = 0.0
        self.reset_rec = False
        self._interrupt_lock = threading.Lock()
        self.fullscreen = False
        self.vosk = None
        self.whisper = None
        self.claude = None
        self.voice: Voice | None = None
        self._llm_stream = None
        self.history = load_history() if REMEMBER else []

        self.need_key = False       # falta una clave válida: un toque en la bolita vuelve a pedirla
        self.want_key = False       # lo levanta cualquier hilo; tick() (hilo de la ventana) abre el diálogo
        self.retry_text = None      # la orden que falló por clave inválida, para repetirla

        problems = collect_problems()
        if problems:
            for p in problems:
                log.error(p)
            self.status = problems[0] + "  (python sintia.py --doctor)"
        elif not os.environ.get("ANTHROPIC_API_KEY"):
            self.need_key = True
            self.want_key = True
            self.status = "Falta la clave de API…"
        else:
            self.status = "Cargando…"
            self.start_boot()

        root.bind("<Button-1>", self.on_click)
        root.bind("<space>", self.on_click)
        root.bind("<F11>", self.toggle_fullscreen)
        root.bind("<Escape>", self.exit_fullscreen)

        self.t0 = time.time()
        self.tick()

    # ------------------------------------------------------- Arranque
    def start_boot(self):
        threading.Thread(target=self.boot, daemon=True, name="boot").start()

    def boot(self):
        """Carga lo pesado fuera del hilo de la ventana, para que aparezca al instante."""
        try:
            self.claude = make_client()
            self.voice = Voice(self.cancel, self._set_level, self._show_subtitle)
            SetLogLevel(-1)
            self.vosk = Model(str(VOSK_MODEL_DIR))
            if WHISPER_MODEL_PATH:
                if not WHISPER_MODEL_PATH.is_file():
                    log.warning("No encuentro el modelo Whisper (%s); seguiré con Vosk.", WHISPER_MODEL_PATH)
                elif WhisperCppModel is None or np is None:
                    log.warning("pywhispercpp/NumPy no está disponible (%s); seguiré con Vosk.", _WHISPER_ERROR or _NUMPY_ERROR)
                else:
                    try:
                        self.whisper = WhisperCppModel(str(WHISPER_MODEL_PATH), n_threads=WHISPER_THREADS,
                                                       print_progress=False, print_realtime=False)
                        log.info("Whisper.cpp activo: %s (%s hilos)", WHISPER_MODEL_PATH.name, WHISPER_THREADS)
                    except Exception as whisper_ex:  # noqa: BLE001
                        log.exception("No pude cargar Whisper; usaré Vosk: %s", whisper_ex)
        except Exception as ex:  # noqa: BLE001
            log.exception("No pude arrancar")
            self.set_state("idle", f"No pude arrancar: {str(ex)[:140]}")
            return
        self.ready = True
        self.audio_loop()

    def _set_level(self, v: float):
        self.level = v

    def _show_subtitle(self, text: str):
        """Subtítulo: lo llama la voz justo cuando empieza a decir cada renglón."""
        self.set_state("speaking", text)

    # ------------------------------------------------------- Interacción
    def on_click(self, _event=None):
        """Mientras piensa o habla: la calla. Si no: empieza/cancela la escucha sin decir 'Sintia'."""
        if self.need_key:
            self.want_key = True  # sin clave válida: el toque vuelve a pedirla
            return
        if not self.ready:
            return
        if self.busy:
            self.stop_everything()
        else:
            self.tap.set()

    def prompt_key(self, invalid: bool = False):
        """Pide la clave en una ventana, la guarda y vuelve a intentar lo que quedó pendiente."""
        from tkinter import simpledialog
        msg = ("La clave de API no funcionó.\nPega una válida (empieza con sk-ant-):" if invalid
               else "No encuentro la clave de API.\nPégala aquí (empieza con sk-ant-):")
        key = (simpledialog.askstring("Sintia · clave de API", msg, show="*", parent=self.root) or "").strip()
        if not key:
            self.need_key = True
            self.retry_text = None
            self.set_state("idle", "Sin clave de API no puedo responder. Toca la bolita para ingresarla.")
            return
        os.environ["ANTHROPIC_API_KEY"] = key
        if not save_key(key):
            log.warning("La clave funciona esta sesión, pero no quedó guardada.")
        self.need_key = False
        if self.ready:
            self.claude = make_client()  # el cliente viejo conservaba la clave anterior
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
        stream = self._llm_stream
        if stream is not None:  # corta la petición en curso en vez de esperar su respuesta
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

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
        try:
            audio = whisper_audio_from_chunks(chunks, sample_rate)
            if audio.size < 1600:
                audio = np.pad(audio, (0, 1600 - audio.size))
            segments = self.whisper.transcribe(audio, language="es")
            text = " ".join(str(getattr(seg, "text", "")).strip() for seg in segments
                             if str(getattr(seg, "text", "")).strip()).strip()
            return text or fallback.strip()
        except Exception as ex:  # noqa: BLE001
            log.warning("Whisper falló; uso la transcripción Vosk: %s", ex)
            return fallback.strip()

    # ------------------------------------------- Escucha permanente (hilo)
    def audio_loop(self):
        """Reabre el micrófono si falla o se desconecta."""
        while True:
            try:
                self.mic_session()
            except Exception as ex:  # noqa: BLE001
                msg = f"Micrófono: {ex}"
                log.error(msg)
                self.set_state("idle", msg + ". Reintentando…")
                time.sleep(4)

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
            while True:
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
                self.persist()
                self.say_fixed("Listo, empecemos de cero.")
            else:
                answer = self.stream_answer(text)
                if not answer and not self.cancel.is_set():
                    self.say_fixed("Perdón, no supe qué responder.")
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
        """Pide la respuesta en streaming y manda cada frase a la voz en cuanto está completa."""
        if self.cancel.is_set():
            return ""
        self.history.append({"role": "user", "content": text})
        self.history = trim_history(self.history)

        chunker = SentenceChunker()
        parts: list[str] = []

        def speak(sentence: str):
            self.voice.say(sentence)  # el subtítulo aparece cuando la voz la dice, no antes

        try:
            with self.claude.messages.stream(
                model=CLAUDE_MODEL,
                max_tokens=400,
                system=system_prompt(),
                messages=self.history,
            ) as stream:
                self._llm_stream = stream
                for piece in stream.text_stream:
                    if self.cancel.is_set():
                        break
                    parts.append(piece)
                    for sentence in chunker.feed(piece):
                        speak(sentence)
                if not self.cancel.is_set() and (tail := chunker.flush()):
                    speak(tail)
        except Exception:  # noqa: BLE001
            if not self.cancel.is_set():
                raise
        finally:
            self._llm_stream = None
            answer = "".join(parts).strip()
            if answer:
                if self.cancel.is_set():
                    answer += "\n[respuesta interrumpida por el usuario]"
                self.history.append({"role": "assistant", "content": answer})
            elif self.history and self.history[-1]["role"] == "user":
                self.history.pop()  # el turno falló sin respuesta: que no quede huérfano
            self.persist()
        return answer

    # ------------------------------------------------------ Animación
    def _build_scene(self):
        """Crea los elementos una sola vez; tick() solo los mueve (antes se redibujaba todo 30 veces por segundo)."""
        c = self.canvas
        self.glow_items = [c.create_oval(0, 0, 1, 1, outline="") for _ in range(LAYERS)]
        self.core_item = c.create_oval(0, 0, 1, 1, outline="")
        self.hl_item = c.create_oval(0, 0, 1, 1, outline="")
        self.arc_item = c.create_arc(0, 0, 1, 1, start=0, extent=110, style="arc",
                                     outline="#d9b8ff", width=4, state="hidden")
        self.text_item = c.create_text(0, 0, text="", fill="#aab1c5", font=("Sans", 12), justify="center")
        self._palette_mode = None
        self._text_key = None

    def tick(self):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20 or h < 20:  # la ventana todavía no tiene tamaño real
            self.root.after(100, self.tick)
            return

        cx, cy = w / 2, h * 0.42
        base = min(w, h) * 0.20
        t = time.time() - self.t0
        mode = self.mode

        if mode == "idle":
            r = base * (1 + 0.03 * math.sin(t * 1.5))
        elif mode == "listening":
            self.smooth = self.smooth * 0.75 + self.level * 0.25
            r = base * (1 + min(self.smooth * 5, 0.45))
        elif mode == "thinking":
            r = base * (1 + 0.05 * math.sin(t * 4))
        else:  # speaking: late con el volumen real de la voz
            self.smooth = self.smooth * 0.6 + self.level * 0.4
            r = base * (1 + min(self.smooth * 4, 0.35) + 0.04 * math.sin(t * 6))

        if mode != self._palette_mode:  # colores: solo al cambiar de modo
            pal = PALETTES[mode]
            for item, col in zip(self.glow_items, pal["glow"]):
                c.itemconfigure(item, fill=col)
            c.itemconfigure(self.core_item, fill=pal["core"])
            c.itemconfigure(self.hl_item, fill=pal["hl"])
            c.itemconfigure(self.arc_item, state="normal" if mode == "thinking" else "hidden")
            self._palette_mode = mode

        for i, item in enumerate(self.glow_items):  # de la capa más externa a la más interna
            rr = r * (1 + 0.9 * (LAYERS - i) / LAYERS)
            c.coords(item, cx - rr, cy - rr, cx + rr, cy + rr)
        c.coords(self.core_item, cx - r, cy - r, cx + r, cy + r)
        hl = r * 0.55
        c.coords(self.hl_item, cx - hl * 0.9, cy - r * 0.85, cx + hl * 0.2, cy - r * 0.25)

        if mode == "thinking":
            rr = r * 1.55
            c.coords(self.arc_item, cx - rr, cy - rr, cx + rr, cy + rr)
            c.itemconfigure(self.arc_item, start=(t * 220) % 360)

        status = self.status if len(self.status) <= 240 else self.status[:239] + "…"
        key = (status, w, h)
        if key != self._text_key:  # el texto solo se toca cuando cambia
            c.coords(self.text_item, w / 2, h * 0.82)
            c.itemconfigure(self.text_item, text=status, width=w * 0.85,
                            font=("Sans", max(10, int(min(w, h) * 0.035))))
            self._text_key = key

        self.root.after(50 if mode == "idle" else 33, self.tick)
        if self.want_key:
            invalid = self.want_key == "invalid"
            self.want_key = False  # antes de abrir: el diálogo es modal y tick sigue corriendo debajo
            self.prompt_key(invalid)


# ------------------------------------------------------------------ Doctor
def run_doctor(ping: bool = False) -> int:
    """Revisa uno por uno lo que Sintia necesita. Devuelve 0 si no hay nada roto."""
    fails = 0

    def row(state: str, label: str, detail: str = ""):
        nonlocal fails
        mark = {"ok": "✔", "warn": "!", "fail": "✘"}[state]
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

    # Reconocimiento de voz
    if Model is None:
        row("fail", "vosk", f"{_VOSK_ERROR} → ejecuta setup.sh o setup.ps1")
    else:
        row("ok", "vosk")
    if (VOSK_MODEL_DIR / "am").exists():
        row("ok", "Modelo Vosk (detección/respaldo)", str(VOSK_MODEL_DIR))
    else:
        row("fail", "Modelo Vosk", f"no está en {VOSK_MODEL_DIR} → ejecuta el instalador de tu sistema")
    if WHISPER_MODEL_PATH:
        if WHISPER_MODEL_PATH.is_file() and WhisperCppModel is not None and np is not None:
            row("ok", "Whisper.cpp", f"{WHISPER_MODEL_PATH.name}; {WHISPER_THREADS} hilos")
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
        row("fail", "anthropic", f"{_ANTHROPIC_ERROR} → ejecuta el instalador de tu sistema")
    else:
        row("ok", "anthropic", f"modelo {CLAUDE_MODEL}")
    if os.environ.get("ANTHROPIC_API_KEY"):
        row("ok", "ANTHROPIC_API_KEY", "definida")
    else:
        row("fail", "ANTHROPIC_API_KEY", f"falta; agrégala en {ENV_FILE}")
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
        row("warn", "Internet", "sin conexión: el oído funciona, pero no podrá responder")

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


def main():
    ap = argparse.ArgumentParser(description="Sintia: asistente de voz con bolita.")
    ap.add_argument("--doctor", action="store_true", help="revisa qué falta instalar o configurar")
    ap.add_argument("--ping", action="store_true", help="como --doctor, y prueba la clave con una llamada mínima")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if DEBUG else logging.INFO, format="%(message)s")
    if args.doctor or args.ping:
        sys.exit(run_doctor(ping=args.ping))

    if tk is None:
        hint = "Reinstala Python incluyendo Tcl/Tk" if os.name == "nt" else "instala el paquete python3-tk de tu distribución"
        sys.exit(f"Falta tkinter ({_TK_ERROR}). {hint}.")
    root = tk.Tk()
    SintiaApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
