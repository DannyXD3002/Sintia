"""Claude conversation and persistent chat history."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("sintia")

MAX_HISTORY = 20
MAX_HISTORY_CHARS = 16000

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

Si preguntan qué es la Tecno Academia o piden información sobre ella, responde con este dato \
y no inventes otros detalles:
La Tecno Academia es un espacio de formación creado por el SENA.

"""

_ABBREV = {"sr", "sra", "srta", "dr", "dra", "lic", "ing", "prof", "etc", "av", "tel", "núm", "pág"}
_BOUNDARY = re.compile(r"[.!?…]+[\"')»”]*\s+|\s*\n+\s*")


class SentenceChunker:
    """Split streamed text into speakable sentence-sized pieces."""

    MIN_CHARS = 18

    def __init__(self):
        self.buf = ""

    def _boundary(self) -> int | None:
        for match in _BOUNDARY.finditer(self.buf):
            head = self.buf[:match.end()].strip()
            if len(head) < self.MIN_CHARS:
                continue
            abbreviation = re.search(r"(\w+)\.$", head)
            if abbreviation and abbreviation.group(1).lower() in _ABBREV:
                continue
            return match.end()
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


def system_prompt() -> str:
    """Return the base prompt with the current local date and time."""
    days = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    months = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
              "agosto", "septiembre", "octubre", "noviembre", "diciembre")
    now = time.localtime()
    current_time = (
        f"{days[now.tm_wday]} {now.tm_mday} de {months[now.tm_mon - 1]} de "
        f"{now.tm_year}, {now.tm_hour:02d}:{now.tm_min:02d}"
    )
    return f"{SYSTEM_PROMPT}\n\nFecha y hora actuales: {current_time}."


def friendly_error(ex: Exception, anthropic_module: Any, model_name: str) -> str:
    """Translate provider errors into short Spanish messages suitable for speech."""
    if anthropic_module is not None:
        if isinstance(ex, anthropic_module.AuthenticationError):
            return "Mi clave de acceso no es válida. Escríbela de nuevo en la ventana."
        if isinstance(ex, anthropic_module.NotFoundError):
            return f"No encuentro el modelo {model_name}. Revisa la variable SINTIA_MODEL."
        if isinstance(ex, anthropic_module.RateLimitError):
            return "Estoy recibiendo demasiadas peticiones. Intenta de nuevo en un momento."
        if isinstance(ex, anthropic_module.APIConnectionError):
            return "No tengo conexión a internet en este momento."
        if isinstance(ex, anthropic_module.APIStatusError):
            return f"El servicio respondió con un error {ex.status_code}. Intenta de nuevo."
    return f"Tuve un problema: {str(ex)[:100]}"


def trim_history(history: list) -> list:
    """Keep a bounded, API-valid conversation starting with a user message."""
    history = history[-MAX_HISTORY:]
    while history and history[0]["role"] != "user":
        history.pop(0)
    total = sum(len(message.get("content", "")) for message in history)
    while history and total > MAX_HISTORY_CHARS:
        removed = history.pop(0)
        total -= len(removed.get("content", ""))
        if history and history[0]["role"] == "assistant":
            removed = history.pop(0)
            total -= len(removed.get("content", ""))
    return history


def load_history(history_file: Path) -> list:
    if not history_file.exists():
        return []
    try:
        data = json.loads(history_file.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("El historial no contiene una lista")
        messages = [
            {"role": message["role"], "content": message["content"]}
            for message in data
            if isinstance(message, dict)
            and message.get("role") in ("user", "assistant")
            and isinstance(message.get("content"), str)
        ]
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as ex:
        log.warning("No pude leer el historial %s: %s", history_file, ex)
        return []
    if messages and messages[-1]["role"] == "user":
        messages.pop()
    return trim_history(messages)


def save_history(history: list, history_file: Path):
    try:
        history_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_file = history_file.with_suffix(".tmp")
        temporary_file.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
        if os.name != "nt":
            os.chmod(temporary_file, 0o600)
        temporary_file.replace(history_file)
    except OSError as ex:
        log.warning("No pude guardar el historial: %s", ex)


class ClaudeConversation:
    """Owns Claude streaming, turn history, and cancellation of an active request."""

    def __init__(
        self,
        client: Any,
        model_name: str,
        history: list,
        cancel,
        say: Callable[[str], bool],
        persist: Callable[[], None],
    ):
        self.client = client
        self.model_name = model_name
        self.history = history
        self.cancel = cancel
        self.say = say
        self.persist = persist
        self.active_stream = None

    def close_active_stream(self):
        stream = self.active_stream
        if stream is not None:
            try:
                stream.close()
            except Exception as ex:  # noqa: BLE001
                log.debug("No pude cerrar el stream de Claude: %s", ex)

    def stream_answer(self, text: str) -> str:
        if self.cancel.is_set():
            return ""
        self.history.append({"role": "user", "content": text})
        self.history[:] = trim_history(self.history)

        chunker = SentenceChunker()
        parts: list[str] = []

        try:
            with self.client.messages.stream(
                model=self.model_name,
                max_tokens=400,
                system=system_prompt(),
                messages=self.history,
            ) as stream:
                self.active_stream = stream
                for piece in stream.text_stream:
                    if self.cancel.is_set():
                        break
                    parts.append(piece)
                    for sentence in chunker.feed(piece):
                        self.say(sentence)
                if not self.cancel.is_set() and (tail := chunker.flush()):
                    self.say(tail)
        except Exception:
            if not self.cancel.is_set():
                raise
        finally:
            self.active_stream = None
            answer = "".join(parts).strip()
            if answer:
                if self.cancel.is_set():
                    answer += "\n[respuesta interrumpida por el usuario]"
                self.history.append({"role": "assistant", "content": answer})
            elif self.history and self.history[-1]["role"] == "user":
                self.history.pop()
            self.persist()
        return answer
