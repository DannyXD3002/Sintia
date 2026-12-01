"""Graphical launcher for the Sintia installers."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import signal
import shutil
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog

from setup_compile import install_directory

EVENT_PREFIX = "SINTIA_GUI_EVENT:"
BACKGROUND = "#101820"
PANEL = "#182630"
TEXT = "#eef5f7"
MUTED = "#a9bac2"
ACCENT = "#54d6c6"
ERROR = "#ff827c"


def format_megabytes(value: int | None) -> str:
    if value is None:
        return "—"
    return f"{value / (1024 * 1024):.1f} MB"


def parse_event(line: str) -> dict | None:
    if not line.startswith(EVENT_PREFIX):
        return None
    try:
        event = json.loads(line[len(EVENT_PREFIX) :])
    except json.JSONDecodeError:
        return None
    return event if isinstance(event, dict) else None


def whisper_gpu_setup_requested(args: list[str]) -> bool:
    if "--pc" in args:
        return True
    for index, argument in enumerate(args[:-1]):
        if argument in ("--model", "--modelo"):
            return args[index + 1].casefold() not in {"vosk", "off", "none"}
    return False


def cleanup_downloaded_content(root: Path) -> list[str]:
    root = root.resolve()
    targets = [
        root / "models" / "whisper",
        root / "vosk-model-small-es-0.42",
        root / "downloads" / "vosk-model-small-es-0.42.zip",
        root / "downloads" / "vosk-model-small-es-0.42.zip.part",
        root / "voices" / "es_MX-claude-high.onnx",
        root / "voices" / "es_MX-claude-high.onnx.json",
        root / "voices" / "es_MX-claude-high.onnx.part",
        root / "voices" / "es_MX-claude-high.onnx.json.part",
    ]
    removed = []
    failures = []
    for target in targets:
        resolved = target.resolve()
        if root not in resolved.parents:
            failures.append(f"Ruta fuera del proyecto: {target.name}")
            continue
        try:
            if target.is_symlink() or target.is_file():
                target.unlink(missing_ok=True)
            elif target.is_dir():
                shutil.rmtree(target)
            else:
                continue
            removed.append(str(target.relative_to(root)))
        except OSError as error:
            failures.append(f"{target.name}: {error}")
    if failures:
        raise OSError("No se pudo borrar todo:\n" + "\n".join(failures))
    return removed


class WindowsProcessJob:
    def __init__(self, process: subprocess.Popen):
        if os.name != "nt":
            raise OSError("Los Job Objects solo están disponibles en Windows.")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        self.kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        self.kernel32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_ulong,
        ]
        self.kernel32.SetInformationJobObject.restype = ctypes.c_int
        self.kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.kernel32.AssignProcessToJobObject.restype = ctypes.c_int
        self.kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        self.kernel32.TerminateJobObject.restype = ctypes.c_int
        self.kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        self.kernel32.CloseHandle.restype = ctypes.c_int

        class BasicLimitInformation(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.c_ulong),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_ulong),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_ulong),
                ("SchedulingClass", ctypes.c_ulong),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount",
                "WriteOperationCount",
                "OtherOperationCount",
                "ReadTransferCount",
                "WriteTransferCount",
                "OtherTransferCount",
            )]

        class ExtendedLimitInformation(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimitInformation),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        self.handle = self.kernel32.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = 0x2000
        if not self.kernel32.SetInformationJobObject(
            self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error
        if not self.kernel32.AssignProcessToJobObject(
            self.handle, ctypes.c_void_p(int(process._handle))
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def terminate(self):
        if self.handle:
            self.kernel32.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            self.kernel32.CloseHandle(self.handle)
            self.handle = None


class SetupWindow:
    def __init__(self, root: tk.Tk, project_root: Path, platform_name: str, args: list[str]):
        self.root = root
        self.project_root = project_root.resolve()
        self.platform_name = platform_name
        self.args = args
        self.events: queue.Queue = queue.Queue()
        self.process: subprocess.Popen | None = None
        self.job: WindowsProcessJob | None = None
        self.finished = False
        self.cancelled = False
        self.closing = False
        self.download_component: str | None = None
        self.download_started_at = time.monotonic()
        self.download_start_bytes = 0
        self._arc_start = 90
        self._ring_percent: float | None = None
        self._ring_after_id: str | None = None
        self.exit_code: int | None = None
        self._configure()
        self._build()
        self.root.after(100, self._start)
        self.root.after(100, self._poll_events)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _configure(self):
        self.root.title("Instalación de Sintia")
        self.root.geometry("680x520")
        self.root.minsize(580, 440)
        self.root.configure(bg=BACKGROUND)
        self.root.option_add("*Font", "{Segoe UI} 10")

    def _build(self):
        shell = tk.Frame(self.root, bg=BACKGROUND, padx=26, pady=22)
        shell.pack(fill="both", expand=True)
        tk.Label(
            shell,
            text="Sintia",
            bg=BACKGROUND,
            fg=TEXT,
            font=("Segoe UI", 23, "bold"),
        ).pack(anchor="w")
        tk.Label(
            shell,
            text="Preparando la instalación. Puedes dejar esta ventana abierta.",
            bg=BACKGROUND,
            fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(1, 16))

        panel = tk.Frame(shell, bg=PANEL, padx=18, pady=16)
        panel.pack(fill="x")
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x")
        self.ring = tk.Canvas(row, width=106, height=106, bg=PANEL, highlightthickness=0)
        self.ring.pack(side="left")
        self.component = tk.Label(
            row, text="Iniciando…", bg=PANEL, fg=TEXT, font=("Segoe UI", 13, "bold")
        )
        self.component.pack(side="left", anchor="n", padx=(18, 0), pady=(8, 0))
        self.amount = tk.Label(row, text="", bg=PANEL, fg=MUTED)
        self.amount.pack(side="left", anchor="n", padx=(12, 0), pady=(10, 0))
        self.remaining = tk.Label(panel, text="", bg=PANEL, fg=MUTED, anchor="w")
        self.remaining.pack(fill="x", pady=(8, 0))
        self._draw_ring(None)

        self.log = tk.Text(
            shell,
            height=9,
            bg="#0b1218",
            fg="#d4e0e5",
            insertbackground=TEXT,
            relief="flat",
            padx=12,
            pady=9,
            wrap="word",
            state="disabled",
        )
        self.log.pack(fill="both", expand=True, pady=(16, 12))
        self.log.tag_configure("error", foreground=ERROR)
        self.log.tag_configure("event", foreground=ACCENT)

        buttons = tk.Frame(shell, bg=BACKGROUND)
        buttons.pack(fill="x")
        self.cancel_button = tk.Button(
            buttons,
            text="Cancelar instalación",
            command=self._cancel,
            bg="#33434c",
            fg=TEXT,
            activebackground="#435762",
            activeforeground=TEXT,
            relief="flat",
            padx=15,
            pady=8,
            cursor="hand2",
        )
        self.cancel_button.pack(side="left")
        self.cleanup_button = tk.Button(
            buttons,
            text="Borrar contenido descargado",
            command=self._cleanup,
            bg="#5a3538",
            fg=TEXT,
            activebackground="#744548",
            activeforeground=TEXT,
            relief="flat",
            padx=15,
            pady=8,
            cursor="hand2",
        )
        self.run_button = tk.Button(
            buttons,
            text="Ejecutar Sintia",
            command=self._run_sintia,
            bg=ACCENT,
            fg="#102129",
            activebackground="#71e8da",
            activeforeground="#102129",
            relief="flat",
            padx=18,
            pady=8,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
        )
        self.close_button = tk.Button(
            buttons,
            text="Cerrar",
            command=self.root.destroy,
            bg="#33434c",
            fg=TEXT,
            activebackground="#435762",
            activeforeground=TEXT,
            relief="flat",
            padx=18,
            pady=8,
            cursor="hand2",
        )

    def _write_log(self, text: str, tag: str | None = None):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag or "")
        if int(float(self.log.index("end-1c").split(".")[0])) > 1500:
            self.log.delete("1.0", "201.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _draw_ring(self, percent: float | None):
        self._ring_percent = percent
        if percent is not None and self._ring_after_id is not None:
            self.root.after_cancel(self._ring_after_id)
            self._ring_after_id = None
        self.ring.delete("all")
        self.ring.create_oval(11, 11, 95, 95, outline="#344650", width=8)
        if percent is None:
            self.ring.create_arc(
                11,
                11,
                95,
                95,
                start=self._arc_start,
                extent=82,
                style="arc",
                outline=ACCENT,
                width=8,
            )
            if self._ring_percent is None and not self.finished and not self.cancelled:
                self._arc_start = (self._arc_start - 24) % 360
                if self._ring_after_id is None:
                    self._ring_after_id = self.root.after(110, self._animate_ring)
            center = "…"
        else:
            percent = max(0.0, min(percent, 100.0))
            self.ring.create_arc(
                11,
                11,
                95,
                95,
                start=90,
                extent=-3.6 * percent,
                style="arc",
                outline=ACCENT,
                width=8,
            )
            center = f"{percent:.0f}%"
        self.ring.create_text(
            53, 53, text=center, fill=TEXT, font=("Segoe UI", 13, "bold")
        )

    def _animate_ring(self):
        self._ring_after_id = None
        if self._ring_percent is None and not self.finished and not self.cancelled:
            self._draw_ring(None)

    def _start(self):
        if self.closing:
            return
        child_args = list(self.args)
        skip_key = "--skip-api-key" in child_args or any(
            option in child_args
            for option in ("--regenerate", "--regenerate-model", "--regenerar-modelo")
        )
        key = None
        has_saved_key = self._has_saved_api_key()
        if not skip_key and not has_saved_key:
            key = simpledialog.askstring(
                "Clave de Anthropic (opcional)",
                "Pega tu clave para habilitar respuestas generales con Claude.\n"
                "Déjala vacía si quieres configurarla después.",
                show="*",
                parent=self.root,
            )
        gpu_choice = None
        if whisper_gpu_setup_requested(child_args) and "--offline" not in child_args:
            accepted = messagebox.askyesno(
                "Aceleración GPU opcional",
                "Sintia detectará si hay una GPU compatible. Si la encuentra, "
                "¿permites que el instalador descargue e instale herramientas "
                "de desarrollo para intentar habilitar Vulkan en Whisper? "
                "Puede requerir varios GB y permisos de administrador. "
                "Si eliges No o no hay una GPU compatible, Sintia usará CPU.",
                parent=self.root,
            )
            gpu_choice = "yes" if accepted else "no"
        environment = os.environ.copy()
        environment["SINTIA_SETUP_GUI"] = "1"
        environment["PIP_PROGRESS_BAR"] = "on"
        if key:
            environment["ANTHROPIC_API_KEY"] = key
        elif not skip_key and not has_saved_key:
            child_args.append("--skip-api-key")
        if gpu_choice is not None:
            environment["SINTIA_SETUP_GPU_CHOICE"] = gpu_choice
        command = self._child_command(child_args)
        self._write_log("Instalando componentes; el avance aparecerá aquí.", "event")
        self.component.configure(text="Iniciando instalación…")
        try:
            options = {
                "cwd": str(self.project_root),
                "env": environment,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "stdin": None,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
            }
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            self.process = subprocess.Popen(command, **options)
            if os.name == "nt":
                try:
                    self.job = WindowsProcessJob(self.process)
                except OSError as error:
                    self._write_log(f"No pude agrupar los procesos para cancelar: {error}", "error")
            threading.Thread(target=self._read_output, daemon=True).start()
        except OSError as error:
            self._write_log(f"No pude iniciar el instalador: {error}", "error")
            self._finish(1)

    def _child_command(self, child_args: list[str]) -> list[str]:
        if self.platform_name == "windows":
            powershell = (
                os.environ.get("SystemRoot", r"C:\Windows")
                + r"\System32\WindowsPowerShell\v1.0\powershell.exe"
            )
            return [
                powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.project_root / "setup.ps1"),
                *child_args,
                "--gui-worker",
            ]
        return [
            "bash",
            str(self.project_root / "setup.sh"),
            *child_args,
            "--gui-worker",
        ]

    def _has_saved_api_key(self) -> bool:
        if os.environ.get("ANTHROPIC_API_KEY", "").strip():
            return True
        if self.platform_name == "windows":
            config_root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
            env_file = config_root / "Sintia" / "env"
        else:
            config_root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            env_file = config_root / "sintia" / "env"
        try:
            return any(
                line.partition("=")[0].strip() == "ANTHROPIC_API_KEY"
                and line.partition("=")[2].strip().strip('"\'')
                for line in env_file.read_text(encoding="utf-8-sig").splitlines()
                if not line.lstrip().startswith("#")
            )
        except OSError:
            return False

    def _read_output(self):
        assert self.process is not None and self.process.stdout is not None
        pending = []
        while True:
            char = self.process.stdout.read(1)
            if not char:
                break
            if char in "\r\n":
                if pending:
                    self.events.put(("line", "".join(pending)))
                    pending.clear()
            else:
                pending.append(char)
        if pending:
            self.events.put(("line", "".join(pending)))
        self.events.put(("exit", self.process.wait()))

    def _poll_events(self):
        if self.closing:
            return
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "line":
                    self._handle_line(value)
                elif kind == "exit":
                    self._finish(value)
        except queue.Empty:
            pass
        if not self.finished:
            self.root.after(100, self._poll_events)

    def _handle_line(self, line: str):
        event = parse_event(line)
        if event:
            if event.get("type") == "download":
                self._handle_download(event)
            elif event.get("type") == "stage":
                message = str(event.get("message", ""))
                self.component.configure(text=message)
                self.amount.configure(text="")
                self.remaining.configure(text="")
                self._draw_ring(None)
                self._write_log(message, "event")
            return
        clean = line.strip()
        if not clean or clean.startswith("SINTIA_GUI_EVENT:"):
            return
        self._write_log(clean, "error" if "error" in clean.lower() or "falló" in clean.lower() else None)

    def _handle_download(self, event: dict):
        component = str(event.get("component", "componente"))
        downloaded = max(0, int(event.get("downloaded") or 0))
        if component != self.download_component:
            self.download_component = component
            self.download_started_at = time.monotonic()
            self.download_start_bytes = downloaded
        self.component.configure(text=f"Descargando {component}")
        total_value = event.get("total")
        total = int(total_value) if total_value not in (None, 0, "0") else None
        if total:
            percent = min(100.0, 100.0 * downloaded / total)
            self._draw_ring(percent)
            missing = max(0, total - downloaded)
            elapsed = max(time.monotonic() - self.download_started_at, 0.1)
            speed = max(0, downloaded - self.download_start_bytes) / elapsed
            eta = missing / speed if speed > 1 else None
            self.amount.configure(text=f"{format_megabytes(downloaded)} / {format_megabytes(total)}")
            eta_text = f" · quedan {self._format_duration(eta)}" if eta is not None else ""
            self.remaining.configure(text=f"Faltan {format_megabytes(missing)}{eta_text}")
        else:
            self._draw_ring(None)
            self.amount.configure(text=f"{format_megabytes(downloaded)} descargados")
            self.remaining.configure(text="El servidor no informó el tamaño total.")

    @staticmethod
    def _format_duration(seconds: float) -> str:
        seconds = max(0, int(seconds))
        if seconds < 60:
            return f"{seconds} s"
        minutes, seconds = divmod(seconds, 60)
        if minutes < 60:
            return f"{minutes} min {seconds} s"
        hours, minutes = divmod(minutes, 60)
        return f"{hours} h {minutes} min"

    def _cancel(self):
        if self.process is None or self.process.poll() is not None:
            return
        if not messagebox.askyesno(
            "Cancelar instalación",
            "¿Cancelar la instalación? Se detendrán las tareas activas y podrás borrar "
            "los modelos y archivos descargados.",
            parent=self.root,
        ):
            return
        self.cancelled = True
        self.cancel_button.configure(state="disabled", text="Cancelando…")
        self.component.configure(text="Cancelando instalación…")
        self._draw_ring(None)
        try:
            if self.job is not None:
                self.job.terminate()
            elif os.name == "nt":
                self.process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(self.process.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            self.process.terminate()
        self.root.after(3000, self._force_cancel)

    def _force_cancel(self):
        if self.process is None or self.process.poll() is not None:
            return
        try:
            if self.job is not None:
                self.job.terminate()
            elif os.name == "nt":
                self.process.kill()
            else:
                os.killpg(self.process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            self.process.kill()

    def _finish(self, exit_code: int):
        if self.finished:
            return
        self.finished = True
        self.exit_code = 130 if self.cancelled else exit_code
        if self.job is not None:
            self.job.close()
        self.cancel_button.pack_forget()
        if self.cancelled:
            self.component.configure(text="Instalación cancelada")
            self.amount.configure(text="")
            self.remaining.configure(text="Puedes borrar los modelos y archivos descargados.")
            self._draw_ring(0)
            self.cleanup_button.pack(side="left")
            self.close_button.pack(side="right")
            self._write_log("La instalación se canceló. La configuración existente se conserva.", "error")
        elif exit_code == 0:
            app_menu = "menú Inicio" if self.platform_name == "windows" else "menú de aplicaciones"
            self.component.configure(text="¡Sintia está lista!")
            self.amount.configure(text="")
            self.remaining.configure(
                text=f"Instalación terminada. Pulsa «Ejecutar Sintia» o búscala en el {app_menu}."
            )
            self._draw_ring(100)
            self.run_button.pack(side="right")
            self.close_button.pack(side="right", padx=(0, 8))
            self._write_log("Instalación terminada. Sintia quedó lista para ejecutarse.", "event")
        else:
            self.component.configure(text="La instalación no terminó")
            self.amount.configure(text="")
            self.remaining.configure(text="Revisa el mensaje de error antes de volver a intentarlo.")
            self._draw_ring(0)
            self.cleanup_button.pack(side="left")
            self.close_button.pack(side="right")
            self._write_log(f"El instalador terminó con código {exit_code}.", "error")

    def _cleanup(self):
        if not messagebox.askyesno(
            "Borrar contenido descargado",
            "Se borrarán los modelos Whisper, el modelo Vosk, la voz Piper predeterminada "
            "y el archivo ZIP de Vosk. Se conservarán la configuración, el historial y "
            "el entorno virtual de Python. ¿Continuar?",
            parent=self.root,
        ):
            return
        try:
            removed = cleanup_downloaded_content(self.project_root)
        except OSError as error:
            messagebox.showerror("No se pudo borrar todo", str(error), parent=self.root)
            return
        self._write_log(
            "Contenido borrado: " + (", ".join(removed) if removed else "no había archivos"),
            "event",
        )
        self.component.configure(text="Limpieza completada")
        self.remaining.configure(text="La configuración y el entorno de Python siguen intactos.")
        self.cleanup_button.configure(state="disabled")

    def _run_sintia(self):
        compile_requested = any(
            argument in {"--compile", "--compile-windows", "--compile-linux"}
            for argument in self.args
        )
        if compile_requested:
            install_dir = install_directory(self.platform_name)
            executable = install_dir / (
                "Sintia.exe" if self.platform_name == "windows" else "Sintia"
            )
            command = [str(executable)]
            working_directory = install_dir
        else:
            if self.platform_name == "windows":
                python = self.project_root / ".venv" / "Scripts" / "pythonw.exe"
                if not python.is_file():
                    python = self.project_root / ".venv" / "Scripts" / "python.exe"
            else:
                python = self.project_root / "venv" / "bin" / "python"
            command = [str(python), str(self.project_root / "sintia.py")]
            working_directory = self.project_root
        try:
            subprocess.Popen(
                command,
                cwd=str(working_directory),
                start_new_session=(os.name != "nt"),
                creationflags=subprocess.DETACHED_PROCESS if os.name == "nt" else 0,
            )
        except OSError as error:
            messagebox.showerror("No se pudo iniciar Sintia", str(error), parent=self.root)
            return
        self.root.destroy()

    def _close(self):
        if self.process is not None and self.process.poll() is None:
            if not messagebox.askyesno(
                "Instalación en curso",
                "La instalación sigue activa. ¿Quieres cancelarla y cerrar?",
                parent=self.root,
            ):
                return
            self.cancelled = True
            try:
                if self.job is not None:
                    self.job.terminate()
                elif os.name == "nt":
                    self.process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(self.process.pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                self.process.terminate()
            self.root.after(3000, self._force_cancel)
            self.closing = True
            self.root.after(3500, self.root.destroy)
            return
        self.root.destroy()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interfaz gráfica del instalador de Sintia.")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--platform", required=True, choices=("windows", "linux"))
    parser.add_argument("setup_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    setup_args = args.setup_args
    if setup_args and setup_args[0] == "--":
        setup_args = setup_args[1:]
    root = tk.Tk()
    window = SetupWindow(root, args.root, args.platform, setup_args)
    root.mainloop()
    return window.exit_code if window.exit_code is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
