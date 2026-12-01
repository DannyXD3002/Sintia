"""Audio-device selection and signal-level helpers."""

from __future__ import annotations

import math
from array import array


def rms_level(data: bytes) -> float:
    """Return the normalized RMS level of a PCM int16 block."""
    samples = array("h")
    samples.frombytes(data[: len(data) - len(data) % 2])
    samples = samples[::4]
    if not samples:
        return 0.0
    total = sum(sample * sample for sample in samples) / len(samples)
    return min(math.sqrt(total) / 32768.0, 1.0)


def pick_mic(sounddevice, mic_wanted: str):
    """Choose the requested microphone, then the default, then a likely system default."""
    devices = sounddevice.query_devices()
    inputs = [(index, device) for index, device in enumerate(devices) if device["max_input_channels"] > 0]
    if not inputs:
        raise RuntimeError("no veo ningún micrófono conectado")

    if mic_wanted:
        if mic_wanted.isdigit():
            found = [item for item in inputs if item[0] == int(mic_wanted)]
        else:
            found = [item for item in inputs if mic_wanted.lower() in item[1]["name"].lower()]
        if not found:
            raise RuntimeError(f"no encuentro el micrófono «{mic_wanted}»")
        return found[0]

    try:
        default = sounddevice.default.device[0]
    except Exception:  # noqa: BLE001
        default = -1
    for index, device in inputs:
        if index == default:
            return index, device
    for preferred in ("pipewire", "pulse", "default"):
        for index, device in inputs:
            if preferred in device["name"].lower():
                return index, device
    return inputs[0]


def pick_rate(sounddevice, dev_index, dev_info) -> int:
    """Prefer 16 kHz, otherwise use the device's default rate."""
    for rate in (16000, int(dev_info["default_samplerate"])):
        try:
            sounddevice.check_input_settings(
                device=dev_index, channels=1, dtype="int16", samplerate=rate
            )
            return rate
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("el micrófono no acepta una frecuencia compatible")


def out_candidates(sounddevice, speaker_wanted: str) -> list:
    """Return output devices ordered by preference."""
    try:
        outputs = [
            (index, device["name"].lower())
            for index, device in enumerate(sounddevice.query_devices())
            if device["max_output_channels"] > 0
        ]
    except Exception:  # noqa: BLE001
        return [None]

    order = []
    if speaker_wanted:
        wanted = speaker_wanted.lower()
        order += [
            index for index, name in outputs
            if (index == int(wanted) if wanted.isdigit() else wanted in name)
        ]
    for preferred in ("pipewire", "pulse", "default"):
        order += [index for index, name in outputs if preferred in name]
    try:
        default = sounddevice.default.device[1]
        if isinstance(default, int) and default >= 0:
            order.append(default)
    except Exception:  # noqa: BLE001
        pass
    order += [index for index, _ in outputs]
    return list(dict.fromkeys(order))
