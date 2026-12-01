"""Tk view for Sintia's animated orb and click-to-type prompt."""

from __future__ import annotations

import math
import time

try:
    import tkinter as tk
except ImportError:
    tk = None

BG = "#0b0d14"
COLORS = {
    "idle": ("#4f7cff", "#1b2a5e"),
    "listening": ("#2ee6a6", "#0f5c45"),
    "thinking": ("#b06bff", "#3e2468"),
    "speaking": ("#ff9f43", "#6b3d12"),
}
LAYERS = 9


def _mix(first: str, second: str, amount: float) -> str:
    a = [int(first[index:index + 2], 16) for index in (1, 3, 5)]
    b = [int(second[index:index + 2], 16) for index in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(
        int(a[index] + (b[index] - a[index]) * amount) for index in range(3)
    )


def _palette(core: str, glow: str) -> dict:
    return {
        "glow": [_mix(glow, BG, (index / LAYERS) ** 0.6)
                 for index in range(LAYERS, 0, -1)],
        "core": core,
        "hl": _mix(core, "#ffffff", 0.35),
    }


PALETTES = {mode: _palette(*colors) for mode, colors in COLORS.items()}


class OrbView:
    """Render Sintia full-screen with hidden text entry and discreet settings access."""

    def __init__(self, root, state_provider, on_click, on_text, on_frame, on_settings, idle_message: str):
        if tk is None:
            raise RuntimeError("tkinter no está disponible")
        self.root = root
        self.state_provider = state_provider
        self.on_click = on_click
        self.on_text = on_text
        self.on_frame = on_frame
        self.on_settings = on_settings
        self.idle_message = idle_message
        self.smooth = 0.0
        self.t0 = time.time()
        self._palette_mode = None
        self._text_key = None
        self._editing = False

        root.title("Sintia")
        root.configure(bg=BG)
        root.geometry("480x520")
        root.minsize(260, 300)
        root.attributes("-fullscreen", True)

        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.glow_items = [
            self.canvas.create_oval(0, 0, 1, 1, outline="") for _ in range(LAYERS)
        ]
        self.core_item = self.canvas.create_oval(0, 0, 1, 1, outline="")
        self.hl_item = self.canvas.create_oval(0, 0, 1, 1, outline="")
        self.arc_item = self.canvas.create_arc(
            0, 0, 1, 1, start=0, extent=110, style="arc",
            outline="#d9b8ff", width=4, state="hidden",
        )
        self.entry = tk.Entry(
            self.canvas,
            bg=BG,
            fg="#aab1c5",
            insertbackground="#aab1c5",
            relief="flat",
            borderwidth=0,
            justify="center",
            font=("Sans", 12),
        )
        self.entry_window = self.canvas.create_window(
            0, 0, window=self.entry, state="hidden", height=30
        )
        self.text_item = self.canvas.create_text(
            0, 0, text="", fill="#aab1c5", font=("Sans", 12), justify="center"
        )
        self.brand_item = self.canvas.create_text(
            0,
            0,
            text="S I N T I A",
            fill="#aab4ca",
            font=("Segoe UI", 13, "bold"),
        )
        self.tagline_item = self.canvas.create_text(
            0,
            0,
            text="ASISTENTE PERSONAL",
            fill="#5f6c87",
            font=("Segoe UI", 8),
        )
        self.shortcut_item = self.canvas.create_text(
            0,
            0,
            text="F11  ·  alternar pantalla completa",
            fill="#56617a",
            font=("Segoe UI", 8),
        )
        self.settings_bg = self.canvas.create_oval(
            0, 0, 1, 1, fill="#151a29", outline="#293147", width=1, tags=("settings",)
        )
        self.settings_icon = self.canvas.create_text(
            0,
            0,
            text="\u2699",
            fill="#aab1c5",
            font=("Segoe UI Symbol", 17),
            tags=("settings",),
        )
        self.canvas.tag_bind("settings", "<Button-1>", self._settings_clicked)
        self.canvas.tag_bind("settings", "<Enter>", self._settings_hover)
        self.canvas.tag_bind("settings", "<Leave>", self._settings_leave)
        self.canvas.tag_bind(self.text_item, "<Button-1>", self._prompt_clicked)
        self.entry.bind("<Return>", self._submit_text)
        self.entry.bind("<Escape>", self._cancel_text)
        root.bind("<Button-1>", self._root_clicked)
        root.bind("<space>", self._space_pressed)
        self.tick()

    def _root_clicked(self, event):
        if event.widget is self.entry:
            return "break"
        return self.on_click(event)

    def _space_pressed(self, event):
        if self.root.focus_get() is self.entry:
            return None
        return self.on_click(event)

    def _settings_clicked(self, _event=None):
        self.on_settings()
        return "break"

    def _settings_hover(self, _event=None):
        self.canvas.configure(cursor="hand2")
        self.canvas.itemconfigure(self.settings_bg, fill="#202a40", outline="#53658c")

    def _settings_leave(self, _event=None):
        self.canvas.configure(cursor="")
        self.canvas.itemconfigure(self.settings_bg, fill="#151a29", outline="#293147")

    def _prompt_clicked(self, _event):
        mode, status, _level, can_type = self.state_provider()
        if mode == "idle" and status == self.idle_message and can_type:
            self._show_text_entry()
            return "break"
        return None

    def _show_text_entry(self):
        self._editing = True
        self.entry.delete(0, tk.END)
        self.canvas.itemconfigure(self.text_item, state="hidden")
        self.canvas.itemconfigure(self.entry_window, state="normal")
        self.entry.focus_set()

    def _hide_text_entry(self):
        self._editing = False
        self.canvas.itemconfigure(self.entry_window, state="hidden")
        self.canvas.itemconfigure(self.text_item, state="normal")

    def _submit_text(self, _event=None):
        text = self.entry.get().strip()
        self._hide_text_entry()
        if text:
            self.on_text(text)
        return "break"

    def _cancel_text(self, _event=None):
        self._hide_text_entry()
        self.root.focus_set()
        return "break"

    def tick(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 20 or height < 20:
            self.root.after(100, self.tick)
            self.on_frame()
            return

        center_x, center_y = width / 2, height * 0.42
        base = min(width, height) * 0.20
        elapsed = time.time() - self.t0
        mode, status, level, _can_type = self.state_provider()

        if mode == "idle":
            radius = base * (1 + 0.03 * math.sin(elapsed * 1.5))
        elif mode == "listening":
            self.smooth = self.smooth * 0.75 + level * 0.25
            radius = base * (1 + min(self.smooth * 5, 0.45))
        elif mode == "thinking":
            radius = base * (1 + 0.05 * math.sin(elapsed * 4))
        else:
            self.smooth = self.smooth * 0.6 + level * 0.4
            radius = base * (1 + min(self.smooth * 4, 0.35) + 0.04 * math.sin(elapsed * 6))

        if mode != self._palette_mode:
            palette = PALETTES[mode]
            for item, color in zip(self.glow_items, palette["glow"]):
                self.canvas.itemconfigure(item, fill=color)
            self.canvas.itemconfigure(self.core_item, fill=palette["core"])
            self.canvas.itemconfigure(self.hl_item, fill=palette["hl"])
            self.canvas.itemconfigure(
                self.arc_item, state="normal" if mode == "thinking" else "hidden"
            )
            self._palette_mode = mode

        for index, item in enumerate(self.glow_items):
            layer_radius = radius * (1 + 0.9 * (LAYERS - index) / LAYERS)
            self.canvas.coords(
                item,
                center_x - layer_radius, center_y - layer_radius,
                center_x + layer_radius, center_y + layer_radius,
            )
        self.canvas.coords(
            self.core_item,
            center_x - radius, center_y - radius,
            center_x + radius, center_y + radius,
        )
        highlight_radius = radius * 0.55
        self.canvas.coords(
            self.hl_item,
            center_x - highlight_radius * 0.9, center_y - radius * 0.85,
            center_x + highlight_radius * 0.2, center_y - radius * 0.25,
        )

        if mode == "thinking":
            arc_radius = radius * 1.55
            self.canvas.coords(
                self.arc_item,
                center_x - arc_radius, center_y - arc_radius,
                center_x + arc_radius, center_y + arc_radius,
            )
            self.canvas.itemconfigure(self.arc_item, start=(elapsed * 220) % 360)

        display_status = status if len(status) <= 240 else status[:239] + "…"
        text_key = (display_status, width, height, self._editing)
        settings_x, settings_y = width - 34, height - 34
        settings_radius = 17
        self.canvas.coords(self.brand_item, width / 2, height * 0.11)
        self.canvas.coords(self.tagline_item, width / 2, height * 0.15)
        self.canvas.coords(self.shortcut_item, width / 2, height - 22)
        self.canvas.coords(
            self.settings_bg,
            settings_x - settings_radius,
            settings_y - settings_radius,
            settings_x + settings_radius,
            settings_y + settings_radius,
        )
        self.canvas.coords(self.settings_icon, settings_x, settings_y - 1)
        if text_key != self._text_key:
            self.canvas.coords(self.text_item, width / 2, height * 0.82)
            self.canvas.coords(self.entry_window, width / 2, height * 0.82)
            self.canvas.itemconfigure(
                self.text_item,
                text=display_status,
                width=width * 0.85,
                state="hidden" if self._editing else "normal",
                font=("Sans", max(10, int(min(width, height) * 0.035))),
            )
            self.canvas.itemconfigure(
                self.entry_window,
                width=max(100, int(width * 0.85)),
                state="normal" if self._editing else "hidden",
            )
            self.entry.configure(font=("Sans", max(10, int(min(width, height) * 0.035))))
            self._text_key = text_key

        self.root.after(50 if mode == "idle" else 33, self.tick)
        self.on_frame()
