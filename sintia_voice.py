"""Speech synthesis, buffering, and audio playback."""

from __future__ import annotations

import io
import logging
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable

from sintia_audio import rms_level

log = logging.getLogger("sintia")


def clean_for_speech(text: str) -> str:
    text = text.replace("%", " por ciento")
    text = re.sub(r"[*_#`>~|\[\]{}]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def subtitle_pieces(text: str, max_chars: int = 70) -> list[str]:
    """Split a sentence into short subtitle lines."""
    pieces, current = [], ""
    for word in text.split():
        if current and len(current) + 1 + len(word) > max_chars:
            pieces.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
        if len(current) >= 30 and current[-1] in ",;:":
            pieces.append(current)
            current = ""
    if current:
        pieces.append(current)
    return pieces or [text]


class Voice:
    """Bounded, cancellable speech synthesis and playback."""

    def __init__(
        self,
        cancel: threading.Event,
        on_level: Callable[[float], None],
        on_subtitle: Callable[[str], None] | None = None,
        *,
        piper_model: Path | None,
        piper_speed: float,
        sounddevice: Any,
        output_candidates: Callable[[], list],
    ):
        self.cancel = cancel
        self.on_level = on_level
        self.on_subtitle = on_subtitle or (lambda text: None)
        self.piper_model = piper_model
        self.piper_speed = piper_speed
        self.sounddevice = sounddevice
        self.output_candidates = output_candidates
        self._last_piece = None
        self.piper = None
        self.engine = "Piper"
        self._syn_cfg = None
        self._text_q: queue.Queue = queue.Queue(maxsize=6)
        self._pcm_q: queue.Queue = queue.Queue(maxsize=2)
        self._cond = threading.Condition()
        self._pending = 0
        self._stream_lock = threading.Lock()
        self._stream = None
        self._stream_rate = None
        self._good_dev = -2
        self._no_sd = False
        self._load_piper()
        threading.Thread(target=self._synth_loop, daemon=True, name="tts-synth").start()
        threading.Thread(target=self._play_loop, daemon=True, name="tts-play").start()

    def _load_piper(self):
        if self.piper_model is None:
            log.warning("No hay modelo Piper; se intentará el motor de voz del sistema")
            return
        try:
            from piper import PiperVoice, SynthesisConfig
            self.piper = PiperVoice.load(self.piper_model)
            self._syn_cfg = SynthesisConfig(length_scale=1.0 / self.piper_speed)
            self.engine = f"piper ({self.piper_model.stem})"
            log.info("Voz: %s", self.engine)
        except Exception as ex:  # noqa: BLE001
            log.warning("No pude cargar Piper (%s); usaré el motor del sistema", ex)

    def say(self, text: str) -> bool:
        text = clean_for_speech(text)
        if not text or self.cancel.is_set():
            return False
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
        """Drain queued speech and abort the block currently playing."""
        removed = 0
        for work_queue in (self._text_q, self._pcm_q):
            while True:
                try:
                    work_queue.get_nowait()
                    work_queue.task_done()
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
        with wave.open(io.BytesIO(wav)) as output:
            if output.getnchannels() != 1 or output.getsampwidth() != 2:
                raise RuntimeError("espeak-ng devolvió un formato de audio inesperado")
            return output.readframes(output.getnframes()), output.getframerate()

    @staticmethod
    def _pyttsx3(text: str) -> tuple[bytes, int]:
        """Use SAPI5 on Windows or the installed system speech engine on Linux."""
        import pyttsx3
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            engine = pyttsx3.init()
            engine.save_to_file(text, path)
            engine.runAndWait()
            engine.stop()
            with wave.open(path, "rb") as output:
                if output.getnchannels() != 1 or output.getsampwidth() != 2:
                    raise RuntimeError("el motor del sistema devolvió un WAV no compatible")
                return output.readframes(output.getnframes()), output.getframerate()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _synth_loop(self):
        if self.piper is not None:
            try:
                self._synthesize("Hola.")
            except Exception as ex:  # noqa: BLE001
                log.debug("No pude precalentar Piper: %s", ex)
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
        order = self.output_candidates()
        if self._good_dev in order:
            order.remove(self._good_dev)
            order.insert(0, self._good_dev)
        for device in order:
            try:
                stream = self.sounddevice.RawOutputStream(
                    samplerate=rate, channels=1, dtype="int16", device=device
                )
                stream.start()
                self._good_dev = device
                log.debug("Salida de audio: %s", device)
                return stream
            except Exception as ex:  # noqa: BLE001
                log.debug("La salida [%s] no sirve: %s", device, ex)
        return None

    def _subtitle_at(self, pieces: list[str], frac: float):
        total = sum(len(piece) for piece in pieces) or 1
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
            with self._stream_lock:
                if self._stream is None or self._stream_rate != rate:
                    old_stream, self._stream = self._stream, None
                    self._stream_rate = None
                    self._dispose_stream(old_stream, abort=False)
                    self._stream = self._open_stream(rate)
                    self._stream_rate = rate if self._stream is not None else None
                stream = self._stream
            if stream is not None:
                step = max(2, int(rate * 0.04) * 2)
                total = max(1, len(pcm))
                for index in range(0, len(pcm), step):
                    if self.cancel.is_set():
                        self._close_stream(abort=True)
                        return
                    block = pcm[index:index + step]
                    self._subtitle_at(pieces, index / total)
                    self.on_level(rms_level(block))
                    with self._stream_lock:
                        if self._stream is not stream:
                            return
                        stream.write(block)
                return
            self._no_sd = True
            log.warning("sounddevice no pudo abrir salida; pruebo reproductor del sistema")
        self._play_external(pcm, rate, pieces)

    def _play_external(self, pcm: bytes, rate: int, pieces: list[str]):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        process = None
        try:
            with wave.open(path, "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(rate)
                output.writeframes(pcm)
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
                player = next((command for command in (["paplay"], ["pw-play"], ["aplay", "-q"])
                               if shutil.which(command[0])), None)
                if player is None:
                    raise RuntimeError("no hay reproductor de audio externo disponible")
                process = subprocess.Popen(
                    player + [path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                while process.poll() is None:
                    if self.cancel.is_set():
                        process.terminate()
                        break
                    self._subtitle_at(pieces, (time.time() - start) / max(duration, 0.01))
                    self.on_level(0.2 + 0.1 * abs(math.sin(time.time() * 9)))
                    time.sleep(0.04)
                if process.poll() is None:
                    process.wait(timeout=2)
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            try:
                os.unlink(path)
            except OSError:
                pass

    @staticmethod
    def _dispose_stream(stream, abort: bool):
        if stream is None:
            return
        try:
            stream.abort() if abort else stream.stop()
        except Exception as ex:  # noqa: BLE001
            log.debug("No pude detener el flujo de audio: %s", ex)
        try:
            stream.close()
        except Exception as ex:  # noqa: BLE001
            log.debug("No pude cerrar el flujo de audio: %s", ex)

    def _close_stream(self, abort: bool = False):
        with self._stream_lock:
            stream, self._stream = self._stream, None
            self._stream_rate = None
            self._dispose_stream(stream, abort)

    def _done(self):
        with self._cond:
            self._pending = max(0, self._pending - 1)
            if self._pending == 0:
                self._close_stream()
                self.on_level(0.0)
                self._cond.notify_all()
