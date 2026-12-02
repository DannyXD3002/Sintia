"""Settings window for connecting Sintia to Home Assistant lights."""

from __future__ import annotations

import logging
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from sintia_smart_home import (
    HomeAssistantController,
    HomeAssistantError,
    LightDevice,
)
from sintia_esp32 import Esp32Controller, Esp32Device, Esp32Error, generate_esp32_token

log = logging.getLogger("sintia")

BG = "#0e1220"
CARD = "#151b2d"
TEXT = "#eef2ff"
MUTED = "#a0abc2"
ACCENT = "#6d8cff"


class HomeAssistantSettingsWindow:
    def __init__(
        self,
        parent,
        controller: HomeAssistantController,
        esp32_controller: Esp32Controller,
        on_close=None,
    ):
        self.controller = controller
        self.esp32_controller = esp32_controller
        self.on_close = on_close or (lambda: None)
        self.closed = False
        self.busy = False
        self.available: dict[str, LightDevice] = {}
        self.esp32_available: dict[str, Esp32Device] = {}

        self.window = tk.Toplevel(parent)
        self.window.title("Ajustes de Sintia")
        self.window.geometry("760x700")
        self.window.minsize(620, 560)
        self.window.configure(bg=BG)
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", self._escape)

        style = ttk.Style(self.window)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Sintia.Treeview",
            background="#101626",
            fieldbackground="#101626",
            foreground=TEXT,
            rowheight=28,
            borderwidth=0,
        )
        style.configure(
            "Sintia.Treeview.Heading",
            background=CARD,
            foreground=MUTED,
            relief="flat",
        )
        style.map(
            "Sintia.Treeview",
            background=[("selected", "#334778")],
            foreground=[("selected", TEXT)],
        )

        page = tk.Frame(self.window, bg=BG)
        page.pack(fill="both", expand=True, padx=22, pady=18)
        self.page_canvas = tk.Canvas(page, bg=BG, highlightthickness=0, borderwidth=0)
        self.page_scrollbar = ttk.Scrollbar(page, orient="vertical", command=self.page_canvas.yview)
        self.page_canvas.configure(yscrollcommand=self.page_scrollbar.set)
        self.page_scrollbar.pack(side="right", fill="y")
        self.page_canvas.pack(side="left", fill="both", expand=True)
        content = tk.Frame(self.page_canvas, bg=BG)
        self._content_window = self.page_canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", self._update_scroll_region)
        self.page_canvas.bind("<Configure>", self._resize_content)
        self.window.bind("<MouseWheel>", self._scroll_page, add="+")
        self.window.bind("<Button-4>", self._scroll_page, add="+")
        self.window.bind("<Button-5>", self._scroll_page, add="+")

        header = tk.Frame(content, bg=BG)
        header.pack(fill="x", pady=(0, 14))
        tk.Label(
            header,
            text="Conecta tus dispositivos",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 19, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Configura Home Assistant una vez y luego pídele a Sintia que encienda o apague una luz.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
            wraplength=680,
            justify="left",
        ).pack(anchor="w", pady=(5, 0))

        connection = self._card(content, "Conexión con Home Assistant", expand=False)
        tk.Label(
            connection,
            text="Dirección local o HTTPS",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w")
        self.url_entry = self._entry(connection)
        self.url_entry.insert(0, controller.connection[0])

        tk.Label(
            connection,
            text="Token de acceso de larga duración",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(10, 0))
        self.token_entry = self._entry(connection, show="•")
        self.token_entry.insert(0, controller.connection[1])

        tk.Label(
            connection,
            text="En Home Assistant: Perfil → Seguridad → Tokens de acceso de larga duración. "
                 "Sintia lo envía solo al servidor que configures y lo guarda localmente; no lo compartas.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
            wraplength=660,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        connect_row = tk.Frame(connection, bg=CARD)
        connect_row.pack(fill="x", pady=(12, 0))
        self.connect_button = tk.Button(
            connect_row,
            text="Conectar y buscar luces",
            command=self._discover,
            bg=ACCENT,
            fg="#ffffff",
            activebackground="#5576e8",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=8,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        self.connect_button.pack(side="left")
        self.disconnect_button = self._button(
            connect_row,
            "Desconectar",
            self._disconnect,
            subtle=True,
        )
        self.disconnect_button.pack(side="left", padx=(8, 0))
        self.status_label = tk.Label(
            connect_row,
            text="",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=410,
            justify="left",
        )
        self.status_label.pack(side="left", padx=(12, 0), fill="x", expand=True)

        available_card = self._card(content, "Luces encontradas")
        self.available_tree = self._tree(
            available_card,
            (("name", "Nombre", 250), ("entity", "Identificador", 300)),
        )

        add_row = tk.Frame(available_card, bg=CARD)
        add_row.pack(fill="x", pady=(8, 0))
        tk.Label(add_row, text="Nombre para Sintia", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.alias_entry = self._entry(
            add_row,
            width=22,
            pack_options={"side": "left", "padx": (8, 12)},
        )
        self.add_button = self._button(add_row, "Agregar luz", self._add_selected)
        self.add_button.pack(side="right")

        configured_card = self._card(content, "Dispositivos configurados")
        self.configured_tree = self._tree(
            configured_card,
            (("name", "Nombre", 220), ("entity", "Entidad de Home Assistant", 330)),
        )

        actions = tk.Frame(configured_card, bg=CARD)
        actions.pack(fill="x", pady=(8, 0))
        self.on_button = self._button(actions, "Encender", lambda: self._control_selected("turn_on"))
        self.on_button.pack(side="left")
        self.off_button = self._button(actions, "Apagar", lambda: self._control_selected("turn_off"))
        self.off_button.pack(side="left", padx=(8, 0))
        self.remove_button = self._button(actions, "Quitar", self._remove_selected, subtle=True)
        self.remove_button.pack(side="right")

        esp32_card = self._card(content, "ESP32 en la red local")
        tk.Label(
            esp32_card,
            text="Conecta el ESP32 por su IP local. El token debe coincidir con SECRET_SINTIA_LOCAL_TOKEN en Arduino Cloud.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
            wraplength=660,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        tk.Label(esp32_card, text="Dirección local del ESP32", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
        self.esp32_url_entry = self._entry(esp32_card)
        self.esp32_url_entry.insert(0, esp32_controller.connection[0])
        tk.Label(
            esp32_card,
            text="Token local (32 caracteres o más)",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(8, 0))
        token_row = tk.Frame(esp32_card, bg=CARD)
        token_row.pack(fill="x", pady=(4, 0))
        self.esp32_token_entry = self._entry(
            token_row,
            show="•",
            pack_options={"side": "left", "fill": "x", "expand": True, "padx": (0, 8)},
        )
        self.esp32_token_entry.insert(0, esp32_controller.connection[1])
        self.esp32_generate_token_button = self._button(
            token_row,
            "Generar y copiar token",
            self._generate_esp32_token,
        )
        self.esp32_generate_token_button.pack(side="right")

        tk.Label(
            esp32_card,
            text="El botón crea un token seguro y lo copia. Pégalo también en el secreto "
                 "SECRET_SINTIA_LOCAL_TOKEN de Arduino IoT Cloud y vuelve a subir el sketch.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
            wraplength=660,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

        esp32_connect_row = tk.Frame(esp32_card, bg=CARD)
        esp32_connect_row.pack(fill="x", pady=(10, 0))
        self.esp32_connect_button = self._button(esp32_connect_row, "Conectar y buscar", self._discover_esp32)
        self.esp32_connect_button.pack(side="left")
        self.esp32_disconnect_button = self._button(
            esp32_connect_row,
            "Desconectar",
            self._disconnect_esp32,
            subtle=True,
        )
        self.esp32_disconnect_button.pack(side="left", padx=(8, 0))
        self.esp32_status_label = tk.Label(
            esp32_connect_row,
            text="",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=400,
            justify="left",
        )
        self.esp32_status_label.pack(side="left", padx=(12, 0), fill="x", expand=True)

        self.esp32_available_tree = self._tree(
            esp32_card,
            (("name", "Salida ESP32", 250), ("entity", "Identificador", 300)),
        )
        esp32_add_row = tk.Frame(esp32_card, bg=CARD)
        esp32_add_row.pack(fill="x", pady=(8, 0))
        tk.Label(esp32_add_row, text="Nombre para Sintia", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.esp32_alias_entry = self._entry(
            esp32_add_row,
            width=22,
            pack_options={"side": "left", "padx": (8, 12)},
        )
        self.esp32_add_button = self._button(esp32_add_row, "Agregar salida", self._add_esp32_selected)
        self.esp32_add_button.pack(side="right")

        self.esp32_configured_tree = self._tree(
            esp32_card,
            (("name", "Nombre", 220), ("entity", "Salida ESP32", 330)),
        )
        esp32_actions = tk.Frame(esp32_card, bg=CARD)
        esp32_actions.pack(fill="x", pady=(8, 0))
        self.esp32_on_button = self._button(
            esp32_actions, "Activar", lambda: self._control_esp32_selected("turn_on")
        )
        self.esp32_on_button.pack(side="left")
        self.esp32_off_button = self._button(
            esp32_actions, "Desactivar", lambda: self._control_esp32_selected("turn_off")
        )
        self.esp32_off_button.pack(side="left", padx=(8, 0))
        self.esp32_remove_button = self._button(
            esp32_actions, "Quitar", self._remove_esp32_selected, subtle=True
        )
        self.esp32_remove_button.pack(side="right")

        self._refresh_configured()
        self._refresh_esp32_configured()
        self.window.grab_set()
        self.url_entry.focus_set()

    def _card(self, parent, title: str, expand: bool = True):
        frame = tk.Frame(parent, bg=CARD, padx=14, pady=12)
        frame.pack(fill="both", expand=expand, pady=(0, 10))
        tk.Label(
            frame,
            text=title,
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(0, 8))
        return frame

    def _update_scroll_region(self, _event=None):
        self.page_canvas.configure(scrollregion=self.page_canvas.bbox("all"))

    def _resize_content(self, event):
        self.page_canvas.itemconfigure(self._content_window, width=event.width)

    def _scroll_page(self, event):
        if isinstance(event.widget, ttk.Treeview):
            return None
        if getattr(event, "num", None) == 4:
            steps = -1
        elif getattr(event, "num", None) == 5:
            steps = 1
        else:
            delta = getattr(event, "delta", 0)
            steps = -int(delta / 120) if delta else 0
            if not steps and delta:
                steps = -1 if delta > 0 else 1
        if steps:
            self.page_canvas.yview_scroll(steps, "units")
        return "break"

    @staticmethod
    def _entry(parent, pack_options=None, **options):
        options.setdefault("width", 48)
        entry = tk.Entry(
            parent,
            bg="#101626",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground="#303a52",
            highlightcolor=ACCENT,
            font=("Segoe UI", 10),
            **options,
        )
        entry.pack(**(pack_options or {"fill": "x", "pady": (4, 0)}))
        return entry

    @staticmethod
    def _button(parent, text: str, command, subtle: bool = False):
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg="#26324d" if subtle else "#263c70",
            fg=TEXT,
            activebackground="#35486c",
            activeforeground=TEXT,
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
            font=("Segoe UI", 9),
        )

    @staticmethod
    def _tree(parent, columns):
        panel = tk.Frame(parent, bg=CARD)
        panel.pack(fill="both", expand=True)
        tree = ttk.Treeview(
            panel,
            columns=tuple(column[0] for column in columns),
            show="headings",
            height=3,
            style="Sintia.Treeview",
            selectmode="browse",
        )
        for key, label, width in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=100, stretch=True)
        scrollbar = ttk.Scrollbar(panel, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        return tree

    def _set_status(self, message: str, error: bool = False, label=None):
        (label or self.status_label).configure(fg="#ff9b9b" if error else "#9be7c4", text=message)

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for entry in (self.url_entry, self.token_entry, self.esp32_url_entry, self.esp32_token_entry):
            entry.configure(state=state)
        self.esp32_generate_token_button.configure(state=state)
        for button in (
            self.connect_button,
            self.disconnect_button,
            self.add_button,
            self.on_button,
            self.off_button,
            self.remove_button,
            self.esp32_connect_button,
            self.esp32_disconnect_button,
            self.esp32_add_button,
            self.esp32_on_button,
            self.esp32_off_button,
            self.esp32_remove_button,
        ):
            button.configure(state=state)

    def _schedule(self, callback):
        if self.closed:
            return
        try:
            self.window.after(0, callback)
        except tk.TclError:
            self.closed = True

    def _run_async(self, work, on_success, success_message: str, busy_message: str, status_label=None):
        if self.busy:
            return
        status_label = status_label or self.status_label
        self._set_busy(True)
        self._set_status(busy_message, label=status_label)

        def worker():
            try:
                result = work()
            except (HomeAssistantError, Esp32Error, ValueError, OSError) as ex:
                message = str(ex)
                self._schedule(lambda: self._finish_task(message, None, None, True, status_label))
            except Exception:
                log.exception("Error inesperado en los ajustes de dispositivos")
                self._schedule(
                    lambda: self._finish_task(
                        "Ocurrió un error inesperado al comunicarse con el dispositivo.",
                        None,
                        None,
                        True,
                        status_label,
                    )
                )
            else:
                self._schedule(
                    lambda: self._finish_task(success_message, result, on_success, False, status_label)
                )

        threading.Thread(target=worker, daemon=True, name="home-assistant-settings").start()

    def _finish_task(self, message: str, result, on_success, error: bool, status_label=None):
        if self.closed:
            return
        self._set_busy(False)
        self._set_status(message, error, status_label)
        if on_success is not None and not error:
            on_success(result)

    def _discover(self):
        url = self.url_entry.get().strip()
        token = self.token_entry.get().strip()

        def discover():
            devices = self.controller.discover_lights(url, token)
            self.controller.save_connection(url, token)
            return devices

        self._run_async(
            discover,
            self._show_available,
            "Conectado. Buscando luces…",
            "Conectando…",
        )

    def _disconnect(self):
        if not messagebox.askyesno(
            "Desconectar Home Assistant",
            "Se borrará el token y las luces guardadas en Sintia. ¿Continuar?",
            parent=self.window,
        ):
            return
        try:
            self.controller.disconnect()
        except OSError as ex:
            self._set_status(f"No pude guardar el cambio: {ex}", error=True)
            return
        self.url_entry.delete(0, tk.END)
        self.token_entry.delete(0, tk.END)
        self.available.clear()
        self.available_tree.delete(*self.available_tree.get_children())
        self._refresh_configured()
        self._set_status("Home Assistant desconectado.")

    def _show_available(self, devices: list[LightDevice]):
        self.available = {device.entity_id: device for device in devices}
        self.available_tree.delete(*self.available_tree.get_children())
        for device in devices:
            self.available_tree.insert("", "end", iid=device.entity_id, values=(device.name, device.entity_id))
        if not devices:
            self._set_status("Conectado, pero no encontré luces.", error=True)
        else:
            self._set_status(f"Conectado: encontré {len(devices)} luz/luces.")

    def _add_selected(self):
        selection = self.available_tree.selection()
        if not selection:
            self._set_status("Selecciona una luz para agregarla.", error=True)
            return
        device = self.available.get(selection[0])
        if device is None:
            self._set_status("No pude leer la luz seleccionada.", error=True)
            return
        name = self.alias_entry.get().strip() or device.name
        devices = [
            item for item in self.controller.devices
            if item.entity_id != device.entity_id
        ]
        devices.append(LightDevice(device.entity_id, name[:80]))
        try:
            self.controller.save_lights(devices)
        except (OSError, ValueError) as ex:
            self._set_status(str(ex), error=True)
            return
        self.alias_entry.delete(0, tk.END)
        self._refresh_configured()
        self._set_status(f"Agregué {name[:80]}.")

    def _selected_device(self) -> LightDevice | None:
        selection = self.configured_tree.selection()
        if not selection:
            self._set_status("Selecciona una luz configurada.", error=True)
            return None
        entity_id = selection[0]
        return next((device for device in self.controller.devices if device.entity_id == entity_id), None)

    def _control_selected(self, action: str):
        device = self._selected_device()
        if device is None:
            return

        def control():
            self.controller.control_light(device.entity_id, action)

        verb = "encendida" if action == "turn_on" else "apagada"
        self._run_async(
            control,
            lambda _result: None,
            f"Listo, luz {verb}: {device.name}.",
            "Enviando orden…",
        )

    def _remove_selected(self):
        device = self._selected_device()
        if device is None:
            return
        try:
            self.controller.save_lights(
                [item for item in self.controller.devices if item.entity_id != device.entity_id]
            )
        except (OSError, ValueError) as ex:
            self._set_status(str(ex), error=True)
            return
        self._refresh_configured()
        self._set_status(f"Quité {device.name} de Sintia.")

    def _refresh_configured(self):
        self.configured_tree.delete(*self.configured_tree.get_children())
        for device in self.controller.devices:
            self.configured_tree.insert(
                "",
                "end",
                iid=device.entity_id,
                values=(device.name, device.entity_id),
            )

    def _generate_esp32_token(self):
        token = generate_esp32_token()
        self.esp32_token_entry.delete(0, tk.END)
        self.esp32_token_entry.insert(0, token)
        try:
            self.window.clipboard_clear()
            self.window.clipboard_append(token)
            self.window.update_idletasks()
        except tk.TclError:
            self._set_status(
                "Token generado y colocado en el campo. No pude copiarlo al portapapeles.",
                label=self.esp32_status_label,
            )
            return
        self._set_status(
            "Token generado y copiado. Pégalo en SECRET_SINTIA_LOCAL_TOKEN de Arduino IoT Cloud.",
            label=self.esp32_status_label,
        )

    def _discover_esp32(self):
        url = self.esp32_url_entry.get().strip()
        token = self.esp32_token_entry.get().strip()

        def discover():
            devices = self.esp32_controller.discover_devices(url, token)
            self.esp32_controller.save_connection(url, token)
            return devices

        self._run_async(
            discover,
            self._show_esp32_available,
            "ESP32 conectado. Selecciona las salidas que Sintia podrá controlar.",
            "Conectando con el ESP32…",
            status_label=self.esp32_status_label,
        )

    def _disconnect_esp32(self):
        if not messagebox.askyesno(
            "Desconectar ESP32",
            "Se borrarán la dirección, el token y las salidas guardadas en Sintia. ¿Continuar?",
            parent=self.window,
        ):
            return
        try:
            self.esp32_controller.disconnect()
        except OSError as ex:
            self._set_status(f"No pude guardar el cambio: {ex}", error=True, label=self.esp32_status_label)
            return
        self.esp32_url_entry.delete(0, tk.END)
        self.esp32_token_entry.delete(0, tk.END)
        self.esp32_available_tree.delete(*self.esp32_available_tree.get_children())
        self._refresh_esp32_configured()
        self._set_status("ESP32 desconectado.", label=self.esp32_status_label)

    def _show_esp32_available(self, devices: list[Esp32Device]):
        self.esp32_available = {device.device_id: device for device in devices}
        self.esp32_available_tree.delete(*self.esp32_available_tree.get_children())
        for device in devices:
            self.esp32_available_tree.insert(
                "",
                "end",
                iid=device.device_id,
                values=(device.name, device.device_id),
            )
        self._set_status(
            f"Encontré {len(devices)} salida(s) del ESP32.",
            label=self.esp32_status_label,
        )

    def _add_esp32_selected(self):
        selection = self.esp32_available_tree.selection()
        if not selection:
            self._set_status("Selecciona una salida del ESP32.", error=True, label=self.esp32_status_label)
            return
        device = self.esp32_available.get(selection[0])
        if device is None:
            self._set_status("No pude leer la salida seleccionada.", error=True, label=self.esp32_status_label)
            return
        name = self.esp32_alias_entry.get().strip() or device.name
        devices = [
            item for item in self.esp32_controller.devices
            if item.device_id != device.device_id
        ]
        devices.append(Esp32Device(device.device_id, name[:80]))
        try:
            self.esp32_controller.save_devices(devices)
        except (OSError, ValueError) as ex:
            self._set_status(str(ex), error=True, label=self.esp32_status_label)
            return
        self.esp32_alias_entry.delete(0, tk.END)
        self._refresh_esp32_configured()
        self._set_status(f"Agregué {name[:80]}.", label=self.esp32_status_label)

    def _selected_esp32_device(self) -> Esp32Device | None:
        selection = self.esp32_configured_tree.selection()
        if not selection:
            self._set_status("Selecciona una salida configurada.", error=True, label=self.esp32_status_label)
            return None
        device_id = selection[0]
        return next(
            (device for device in self.esp32_controller.devices if device.device_id == device_id),
            None,
        )

    def _control_esp32_selected(self, action: str):
        device = self._selected_esp32_device()
        if device is None:
            return

        def control():
            self.esp32_controller.control_device(device.device_id, action)

        verb = "activé" if action == "turn_on" else "desactivé"
        self._run_async(
            control,
            lambda _result: None,
            f"Listo, {verb} {device.name}.",
            "Enviando orden al ESP32…",
            status_label=self.esp32_status_label,
        )

    def _remove_esp32_selected(self):
        device = self._selected_esp32_device()
        if device is None:
            return
        try:
            self.esp32_controller.save_devices(
                [
                    item for item in self.esp32_controller.devices
                    if item.device_id != device.device_id
                ]
            )
        except (OSError, ValueError) as ex:
            self._set_status(str(ex), error=True, label=self.esp32_status_label)
            return
        self._refresh_esp32_configured()
        self._set_status(f"Quité {device.name} de Sintia.", label=self.esp32_status_label)

    def _refresh_esp32_configured(self):
        self.esp32_configured_tree.delete(*self.esp32_configured_tree.get_children())
        for device in self.esp32_controller.devices:
            self.esp32_configured_tree.insert(
                "",
                "end",
                iid=device.device_id,
                values=(device.name, device.device_id),
            )

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.window.grab_release()
            self.window.destroy()
        except tk.TclError:
            pass
        self.on_close()

    def _escape(self, _event=None):
        self.close()
        return "break"
