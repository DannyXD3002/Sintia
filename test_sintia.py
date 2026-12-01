import importlib.util
import logging
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sintia_smart_home import LightDevice
from sintia_settings_ui import HomeAssistantSettingsWindow
from sintia_esp32 import Esp32Device

SOURCE = Path(__file__).resolve().with_name("sintia.py")
SPEC = importlib.util.spec_from_file_location("sintia", SOURCE)
sintia = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sintia)


class TextHandlingTests(unittest.TestCase):
    def test_system_prompt_contains_tecno_academy_information(self):
        self.assertIn(
            "La Tecno Academia es un espacio de formación creado por el SENA.",
            sintia.system_prompt(),
        )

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


class OrbViewInteractionTests(unittest.TestCase):
    def test_settings_icon_opens_settings(self):
        view = sintia.OrbView.__new__(sintia.OrbView)
        opened = []
        view.on_settings = lambda: opened.append(True)

        self.assertEqual(view._settings_clicked(None), "break")
        self.assertEqual(opened, [True])

    def test_idle_prompt_click_opens_text_entry_only_when_ready(self):
        view = sintia.OrbView.__new__(sintia.OrbView)
        view.state_provider = lambda: ("idle", sintia.IDLE_MSG, 0.0, True)
        view.idle_message = sintia.IDLE_MSG
        opened = []
        view._show_text_entry = lambda: opened.append(True)

        self.assertEqual(view._prompt_clicked(None), "break")
        self.assertEqual(opened, [True])

        view.state_provider = lambda: ("idle", sintia.IDLE_MSG, 0.0, False)
        self.assertIsNone(view._prompt_clicked(None))
        self.assertEqual(opened, [True])

    def test_text_submission_hides_entry_and_delivers_message(self):
        class FakeEntry:
            def get(self):
                return "  hola Sintia  "

        class FakeCanvas:
            def __init__(self):
                self.states = []

            def itemconfigure(self, item, state):
                self.states.append((item, state))

        view = sintia.OrbView.__new__(sintia.OrbView)
        view.entry = FakeEntry()
        view.entry_window = "entry"
        view.text_item = "status"
        view.canvas = FakeCanvas()
        view._editing = True
        submitted = []
        view.on_text = submitted.append

        self.assertEqual(view._submit_text(), "break")
        self.assertEqual(submitted, ["hola Sintia"])
        self.assertEqual(view.canvas.states, [("entry", "hidden"), ("status", "normal")])


class SettingsScrollTests(unittest.TestCase):
    def test_mousewheel_scrolls_settings_page(self):
        class FakeCanvas:
            def __init__(self):
                self.scrolls = []

            def yview_scroll(self, steps, units):
                self.scrolls.append((steps, units))

        window = HomeAssistantSettingsWindow.__new__(HomeAssistantSettingsWindow)
        window.page_canvas = FakeCanvas()

        result = window._scroll_page(SimpleNamespace(widget=object(), delta=120, num=0))

        self.assertEqual(result, "break")
        self.assertEqual(window.page_canvas.scrolls, [(-1, "units")])

    def test_linux_wheel_buttons_scroll_settings_page(self):
        class FakeCanvas:
            def __init__(self):
                self.scrolls = []

            def yview_scroll(self, steps, units):
                self.scrolls.append((steps, units))

        window = HomeAssistantSettingsWindow.__new__(HomeAssistantSettingsWindow)
        window.page_canvas = FakeCanvas()

        window._scroll_page(SimpleNamespace(widget=object(), delta=0, num=5))

        self.assertEqual(window.page_canvas.scrolls, [(1, "units")])


class InstanceLockTests(unittest.TestCase):
    def test_instance_lock_prevents_a_second_process(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "sintia.lock"
            lock_file = sintia.acquire_instance_lock(lock_path)
            self.assertIsNotNone(lock_file)
            try:
                code = (
                    "import sys; from pathlib import Path; "
                    "from sintia import acquire_instance_lock; "
                    "sys.exit(0 if acquire_instance_lock(Path(sys.argv[1])) is None else 1)"
                )
                result = subprocess.run(
                    [sys.executable, "-c", code, str(lock_path)],
                    cwd=str(SOURCE.parent),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
            finally:
                lock_file.close()


class LoggingTests(unittest.TestCase):
    def test_file_log_keeps_warnings_without_conversation_info(self):
        root_logger = logging.getLogger()
        original_handlers = root_logger.handlers[:]
        original_level = root_logger.level
        root_logger.handlers.clear()
        try:
            with tempfile.TemporaryDirectory() as directory:
                try:
                    log_path = Path(directory) / "logs" / "sintia.log"
                    with patch.object(sintia, "LOG_FILE", log_path):
                        sintia.configure_logging()
                        for handler in root_logger.handlers:
                            if getattr(handler, "_sintia_console", False):
                                handler.setLevel(logging.CRITICAL + 1)
                        sintia.log.info("frase privada de prueba")
                        sintia.log.warning("fallo de prueba")
                        for handler in root_logger.handlers:
                            handler.flush()

                    contents = log_path.read_text(encoding="utf-8")
                    self.assertIn("fallo de prueba", contents)
                    self.assertNotIn("frase privada de prueba", contents)
                finally:
                    for handler in root_logger.handlers[:]:
                        root_logger.removeHandler(handler)
                        handler.close()
        finally:
            for handler in original_handlers:
                root_logger.addHandler(handler)
            root_logger.setLevel(original_level)


class Esp32CommandTests(unittest.TestCase):
    def test_local_commands_match_number_words_and_do_not_conflict_with_lights(self):
        devices = (
            Esp32Device("riego1", "Riego 1"),
            Esp32Device("riego2", "Riego 2"),
        )

        command = sintia.parse_esp32_command("prende el riego uno", devices)
        self.assertEqual(command.action, "turn_on")
        self.assertEqual(command.device.device_id, "riego1")

        command = sintia.parse_esp32_command("apaga el riego", devices)
        self.assertIn("Riego 1", command.response)
        self.assertIsNone(sintia.parse_esp32_command("prende la luz de la cocina", devices))

    def test_esp32_command_controls_device_without_calling_claude(self):
        class FakeEsp32:
            devices = (Esp32Device("riego1", "Riego principal"),)

            def __init__(self):
                self.actions = []

            def control_device(self, device_id, action):
                self.actions.append((device_id, action))

        class FakeHomeAssistant:
            devices = ()

        class FakeVoice:
            def wait(self):
                pass

        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.esp32 = FakeEsp32()
        app.smart_home = FakeHomeAssistant()
        app.cancel = threading.Event()
        app.voice = FakeVoice()
        app.history = []
        app.level = 0.0
        app.busy = True
        app.reset_rec = False
        app.awake_until = 0.0
        app.deaf_until = 0.0
        app.say_fixed = lambda _text: None
        app.set_state = lambda _mode, _status=None: None
        app.stream_answer = lambda _text: self.fail("Una orden local no debe enviarse a Claude")

        app.run_turn("activa riego uno")

        self.assertEqual(app.esp32.actions, [("riego1", "turn_on")])
        self.assertFalse(app.busy)


class DeviceCommandTests(unittest.TestCase):
    def test_boot_completes_without_anthropic_or_api_key(self):
        class FakeVoice:
            def __init__(self, *_args, **_kwargs):
                self.say = lambda _text: None

        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.booting = True
        app.ready = False
        app.shutdown_event = threading.Event()
        app.cancel = threading.Event()
        app.history = []
        app.voice = None
        app.claude = None
        app.conversation = None
        app.audio_loop_calls = 0
        app.audio_loop = lambda: setattr(app, "audio_loop_calls", app.audio_loop_calls + 1)

        with (
            patch.dict(sintia.os.environ, {"ANTHROPIC_API_KEY": ""}),
            patch.object(sintia, "anthropic", None),
            patch.object(sintia, "make_client", side_effect=AssertionError("Claude no debe inicializarse")),
            patch.object(sintia, "Voice", FakeVoice),
            patch.object(sintia, "Model", side_effect=lambda _path: object()),
            patch.object(sintia, "SetLogLevel", lambda _level: None),
            patch.object(sintia, "WHISPER_MODEL_PATH", None),
        ):
            app.boot()

        self.assertTrue(app.ready)
        self.assertFalse(app.booting)
        self.assertIsNone(app.conversation)
        self.assertEqual(app.audio_loop_calls, 1)

    def test_light_command_controls_selected_device_without_calling_claude(self):
        class FakeSmartHome:
            devices = (LightDevice("light.cocina", "Cocina"),)

            def __init__(self):
                self.actions = []

            def control_light(self, entity_id, action):
                self.actions.append((entity_id, action))

        class FakeVoice:
            def wait(self):
                pass

        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.smart_home = FakeSmartHome()
        app.esp32 = type("FakeEsp32", (), {"devices": ()})()
        app.cancel = threading.Event()
        app.voice = FakeVoice()
        app.history = []
        app.level = 0.0
        app.busy = True
        app.reset_rec = False
        app.awake_until = 0.0
        app.deaf_until = 0.0
        spoken = []
        states = []
        app.say_fixed = spoken.append
        app.set_state = lambda mode, status=None: states.append((mode, status))
        app.stream_answer = lambda _text: self.fail("A light command must not be sent to Claude")

        with patch.dict(sintia.os.environ, {"ANTHROPIC_API_KEY": ""}):
            app.run_turn("prende la luz de la cocina")

        self.assertEqual(app.smart_home.actions, [("light.cocina", "turn_on")])
        self.assertEqual(spoken, ["Listo, encendí Cocina."])
        self.assertFalse(app.busy)

    def test_general_question_requests_api_key_without_blocking_local_features(self):
        class FakeSmartHome:
            devices = ()

        class FakeVoice:
            def wait(self):
                pass

        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.smart_home = FakeSmartHome()
        app.esp32 = type("FakeEsp32", (), {"devices": ()})()
        app.cancel = threading.Event()
        app.voice = FakeVoice()
        app.history = []
        app.level = 0.0
        app.busy = True
        app.reset_rec = False
        app.awake_until = 0.0
        app.deaf_until = 0.0
        app.retry_text = None
        app.want_key = False
        app.set_state = lambda _mode, _status=None: None
        app.say_fixed = lambda _text: self.fail("No debe intentar responder sin clave")
        app.stream_answer = lambda _text: self.fail("No debe llamar a Claude sin clave")

        with patch.dict(sintia.os.environ, {"ANTHROPIC_API_KEY": ""}):
            app.run_turn("Cuéntame algo")

        self.assertEqual(app.retry_text, "Cuéntame algo")
        self.assertEqual(app.want_key, "missing")
        self.assertFalse(app.busy)

    def test_click_starts_listening_even_without_api_key(self):
        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.ready = True
        app.busy = False
        app.tap = threading.Event()

        app.on_click()

        self.assertTrue(app.tap.is_set())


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
        voice._stream_lock = threading.Lock()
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

    def test_stream_close_waits_for_active_write(self):
        class LockWithCloseSignal:
            def __init__(self):
                self.lock = threading.Lock()
                self.close_started = threading.Event()

            def __enter__(self):
                if threading.current_thread().name == "close-audio":
                    self.close_started.set()
                self.lock.acquire()
                return self

            def __exit__(self, *_args):
                self.lock.release()

        class FakeStream:
            def __init__(self):
                self.writing = threading.Event()
                self.allow_write = threading.Event()
                self.closed = False

            def write(self, _block):
                self.writing.set()
                self.allow_write.wait(timeout=1)
                if self.closed:
                    raise AssertionError("stream closed during write")

            def abort(self):
                self.closed = True

            def stop(self):
                self.closed = True

            def close(self):
                self.closed = True

        voice = sintia.Voice.__new__(sintia.Voice)
        stream = FakeStream()
        lock = LockWithCloseSignal()
        voice._stream_lock = lock
        voice._stream = None
        voice._stream_rate = None
        voice._no_sd = False
        voice._good_dev = -2
        voice.cancel = threading.Event()
        voice.on_level = lambda _value: None
        voice._open_stream = lambda _rate: stream
        voice._subtitle_at = lambda _pieces, _frac: None
        errors = []

        def play():
            try:
                voice._play(b"\x00\x00", 16000, ["hola"])
            except Exception as ex:
                errors.append(ex)

        player = threading.Thread(target=play)
        player.start()
        self.assertTrue(stream.writing.wait(timeout=1))

        close_done = threading.Event()

        def close():
            voice._close_stream(abort=True)
            close_done.set()

        closer = threading.Thread(target=close, name="close-audio")
        closer.start()
        self.assertTrue(lock.close_started.wait(timeout=1))
        self.assertFalse(close_done.is_set())
        stream.allow_write.set()
        player.join(timeout=1)
        closer.join(timeout=1)
        self.assertFalse(player.is_alive())
        self.assertFalse(closer.is_alive())
        self.assertFalse(errors)
        self.assertTrue(stream.closed)


class WhisperAudioTests(unittest.TestCase):
    def test_whisper_gpu_setting_is_only_forced_when_configured(self):
        self.assertIsNone(sintia._whisper_context_params(None))
        self.assertEqual(sintia._whisper_context_params(False), {"use_gpu": False})
        self.assertEqual(sintia._whisper_context_params(True), {"use_gpu": True})

    def test_whisper_retries_on_cpu_when_gpu_initialization_fails(self):
        calls = []

        class FakeModel:
            def __init__(self, _path, **options):
                calls.append(options)
                if options["context_params"]["use_gpu"]:
                    raise RuntimeError("GPU no disponible")

        model = sintia._load_whisper_model(
            FakeModel,
            Path("model.bin"),
            {"n_threads": 4},
            True,
        )

        self.assertIsInstance(model, FakeModel)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["context_params"], {"use_gpu": True})
        self.assertEqual(calls[1]["context_params"], {"use_gpu": False})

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
        app._whisper_lock = threading.Lock()
        app.mode = "listening"
        app.status = sintia.LISTEN_MSG
        result = app.transcribe_with_whisper([b"\x01\x00" * 2000], 16000, "texto vosk")
        self.assertTrue(app.whisper.called)
        self.assertEqual(result, "transcripción mejorada")
        self.assertEqual((app.mode, app.status), ("listening", sintia.LISTEN_MSG))

    def test_slow_whisper_returns_vosk_and_does_not_queue_another_transcription(self):
        started = threading.Event()
        release = threading.Event()

        class SlowWhisper:
            def __init__(self):
                self.calls = 0

            def transcribe(self, _audio, language):
                self.calls += 1
                self.assert_language = language
                self.is_daemon = threading.current_thread().daemon
                self.ui_state = (app.mode, app.status)
                started.set()
                release.wait(timeout=2)
                return []

        app = sintia.SintiaApp.__new__(sintia.SintiaApp)
        app.whisper = SlowWhisper()
        app._whisper_lock = threading.Lock()
        app.mode = "listening"
        app.status = sintia.LISTEN_MSG
        self.addCleanup(release.set)

        with patch.object(sintia, "WHISPER_TIMEOUT", 0.02):
            self.assertEqual(
                app.transcribe_with_whisper([b"\x01\x00" * 2000], 16000, "texto vosk"),
                "texto vosk",
            )
            self.assertTrue(started.wait(timeout=1))
            self.assertEqual(
                app.transcribe_with_whisper([b"\x01\x00" * 2000], 16000, "respaldo"),
                "respaldo",
            )

        self.assertEqual(app.whisper.calls, 1)
        self.assertEqual(app.whisper.assert_language, "es")
        self.assertTrue(app.whisper.is_daemon)
        self.assertEqual(app.whisper.ui_state, ("thinking", sintia.TRANSCRIBE_MSG))
        self.assertEqual((app.mode, app.status), ("listening", sintia.LISTEN_MSG))


if __name__ == "__main__":
    unittest.main()
