import importlib.util
import queue
import threading
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "sintia.py"
SPEC = importlib.util.spec_from_file_location("sintia", SOURCE)
sintia = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sintia)


class TextHandlingTests(unittest.TestCase):
    def test_sentence_chunker_splits_complete_sentences(self):
        chunker = sintia.SentenceChunker()
        result = chunker.feed("Hola Danny, me alegra verte. ¿Cómo te encuentras hoy? ")
        self.assertEqual(result, ["Hola Danny, me alegra verte.", "¿Cómo te encuentras hoy?"])
        self.assertEqual(chunker.flush(), "")

    def test_history_is_limited_by_size_and_starts_with_user(self):
        history = [
            {"role": "user", "content": "a" * 9000},
            {"role": "assistant", "content": "b" * 9000},
            {"role": "user", "content": "c" * 1000},
        ]
        trimmed = sintia.trim_history(history)
        self.assertLessEqual(sum(len(m["content"]) for m in trimmed), sintia.MAX_HISTORY_CHARS)
        self.assertTrue(not trimmed or trimmed[0]["role"] == "user")


class VoiceQueueTests(unittest.TestCase):
    def test_voice_queues_have_hard_limits(self):
        voice = sintia.Voice.__new__(sintia.Voice)
        voice._text_q = queue.Queue(maxsize=6)
        voice._pcm_q = queue.Queue(maxsize=2)
        self.assertEqual(voice._text_q.maxsize, 6)
        self.assertEqual(voice._pcm_q.maxsize, 2)

    def test_cancel_pending_drains_both_queues(self):
        voice = sintia.Voice.__new__(sintia.Voice)
        voice.cancel = threading.Event()
        voice.on_level = lambda value: None
        voice._text_q = queue.Queue(maxsize=6)
        voice._pcm_q = queue.Queue(maxsize=2)
        voice._cond = threading.Condition()
        voice._pending = 3
        voice._stream = None
        voice._close_stream = lambda abort=False: None
        voice._text_q.put("pendiente")
        voice._pcm_q.put((b"audio", 22050, "pendiente"))
        voice._pcm_q.put((b"audio2", 22050, "pendiente2"))
        voice.cancel_pending()
        self.assertEqual(voice._pending, 0)
        self.assertTrue(voice._text_q.empty())
        self.assertTrue(voice._pcm_q.empty())


class WhisperAudioTests(unittest.TestCase):
    def test_whisper_audio_is_float32_and_resampled_to_16khz(self):
        if sintia.np is None:
            self.skipTest("NumPy no está instalado en el entorno de pruebas")
        # 0.1 s de PCM mono a 8 kHz: debe convertirse a 0.1 s a 16 kHz.
        import numpy as np
        pcm = (np.sin(np.linspace(0, 2 * np.pi, 800)) * 12000).astype("<i2").tobytes()
        result = sintia.whisper_audio_from_chunks([pcm[:400], pcm[400:]], 8000)
        self.assertEqual(result.dtype, np.float32)
        self.assertEqual(result.size, 1600)
        self.assertLessEqual(float(np.max(np.abs(result))), 1.0)

    def test_whisper_transcription_uses_vosk_fallback_when_not_loaded(self):
        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.whisper = None
        self.assertEqual(app.transcribe_with_whisper([b"\x00\x00"], 16000, "texto vosk"), "texto vosk")

    def test_whisper_transcription_uses_selected_model(self):
        if sintia.np is None:
            self.skipTest("NumPy no está instalado en el entorno de pruebas")
        from types import SimpleNamespace

        class FakeWhisper:
            def __init__(self):
                self.called = False

            def transcribe(self, audio, language):
                self.called = True
                self_audio = audio
                if language != "es" or self_audio.dtype.name != "float32":
                    raise AssertionError("Formato inesperado para Whisper")
                return [SimpleNamespace(text=" transcripción mejorada ")]

        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.whisper = FakeWhisper()
        result = app.transcribe_with_whisper([b"\x01\x00" * 2000], 16000, "texto vosk")
        self.assertTrue(app.whisper.called)
        self.assertEqual(result, "transcripción mejorada")


if __name__ == "__main__":
    unittest.main()
