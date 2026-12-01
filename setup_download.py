"""Download setup assets while reporting byte-level progress to the installer UI."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

EVENT_PREFIX = "SINTIA_GUI_EVENT:"
CHUNK_SIZE = 256 * 1024


def _component_name(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".part"):
        name = name[:-5]
    if ".onnx" in name:
        return "Voz Piper"
    if "vosk-model" in name:
        return "Modelo de voz Vosk"
    if name.startswith("ggml-"):
        return f"Modelo Whisper: {name.removeprefix('ggml-').removesuffix('.bin')}"
    return path.name


def _report_progress(component: str, downloaded: int, total: int | None):
    payload = {
        "type": "download",
        "component": component,
        "downloaded": downloaded,
        "total": total,
    }
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def download(url: str, destination: Path, retries: int = 5) -> None:
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    component = _component_name(destination)

    for attempt in range(1, retries + 1):
        offset = partial.stat().st_size if partial.exists() else 0
        headers = {"User-Agent": "Sintia-Setup/1.0"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status = getattr(response, "status", response.getcode())
                if offset and status != 206:
                    offset = 0
                mode = "ab" if offset else "wb"
                content_length = response.headers.get("Content-Length")
                total = int(content_length) + offset if content_length else None
                downloaded = offset
                last_report = 0.0
                _report_progress(component, downloaded, total)
                with partial.open(mode) as output:
                    while True:
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        output.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_report >= 0.15:
                            _report_progress(component, downloaded, total)
                            last_report = now
            os.replace(partial, destination)
            _report_progress(component, destination.stat().st_size, destination.stat().st_size)
            return
        except (OSError, urllib.error.URLError, TimeoutError) as error:
            if attempt == retries:
                raise RuntimeError(f"No se pudo descargar {component}: {error}") from error
            time.sleep(min(2 * attempt, 8))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Descarga un componente de Sintia.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--destination", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        download(args.url, args.destination)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Error de descarga: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
