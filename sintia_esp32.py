"""Authenticated local-network control for the Sintia ESP32 sketch."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

log = logging.getLogger("sintia")

_DEVICE_IDS = {"riego1", "riego2", "zone1", "zone2"}
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._~-]{32,128}$")
_MAX_RESPONSE_BYTES = 64 * 1024
class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, _request, _response, _code, _message, _headers, _new_url):
        return None


_HTTP = build_opener(ProxyHandler({}), _NoRedirectHandler())


class Esp32Error(RuntimeError):
    """A safe, user-facing local ESP32 connection or command error."""


@dataclass(frozen=True)
class Esp32Device:
    device_id: str
    name: str


@dataclass(frozen=True)
class Esp32Command:
    action: str
    device: Esp32Device | None = None
    response: str | None = None


def _is_local_host(host: str) -> bool:
    normalized = host.rstrip(".").casefold()
    if normalized in {"localhost", "esp32"} or normalized.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def validate_esp32_url(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("La dirección del ESP32 debe ser texto.")
    url = value.strip().rstrip("/")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as ex:
        raise ValueError("La dirección del ESP32 no es válida.") from ex
    if (
        parsed.scheme != "http"
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Usa una dirección http:// local válida, sin usuario ni contraseña.")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("El puerto del ESP32 no es válido.")
    if not _is_local_host(hostname):
        raise ValueError("El control local solo admite una dirección privada de tu red.")
    return url


def validate_esp32_token(value: str) -> str:
    if not isinstance(value, str) or not _TOKEN_RE.fullmatch(value.strip()):
        raise ValueError("El token local debe tener entre 32 y 128 caracteres seguros.")
    return value.strip()


def generate_esp32_token() -> str:
    """Generate a cryptographically secure bearer token for the local ESP32 API."""
    return secrets.token_urlsafe(32)


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.casefold())
    normalized = "".join(char for char in normalized if unicodedata.category(char) != "Mn")
    normalized = re.sub(r"\b(?:uno|primero)\b", "1", normalized)
    normalized = re.sub(r"\b(?:dos|segundo)\b", "2", normalized)
    return " ".join(normalized.split())


_TURN_ON = re.compile(r"\b(?:enciende|encender|prende|prender|activa|activar|abre|abrir|riega|regar)\b")
_TURN_OFF = re.compile(r"\b(?:apaga|apagar|desactiva|desactivar|cierra|cerrar|deten|detener|para|parar)\b")
_LOCAL_TARGET = re.compile(r"\b(?:riego|zona|aspersor|aspersores|valvula|valvulas|bomba|bombas)\b")


def parse_esp32_command(text: str, devices: tuple[Esp32Device, ...]) -> Esp32Command | None:
    normalized = _normalize(text)
    turn_on = bool(_TURN_ON.search(normalized))
    turn_off = bool(_TURN_OFF.search(normalized))
    if turn_on == turn_off:
        return None

    matching = [
        device for device in devices
        if _normalize(device.name) and _normalize(device.name) in normalized
    ]
    if not matching and not _LOCAL_TARGET.search(normalized):
        return None

    action = "turn_on" if turn_on else "turn_off"
    if not devices:
        return Esp32Command(
            action,
            response="Todavía no tengo dispositivos del ESP32 configurados. Abre Ajustes para conectarlos.",
        )
    if matching:
        longest_name = max(len(_normalize(device.name)) for device in matching)
        matching = [device for device in matching if len(_normalize(device.name)) == longest_name]
    elif len(devices) == 1:
        matching = [devices[0]]

    if len(matching) != 1:
        names = ", ".join(device.name for device in devices)
        action_text = "activar" if turn_on else "desactivar"
        return Esp32Command(action, response=f"¿Cuál dispositivo quieres {action_text}? Tengo: {names}.")
    return Esp32Command(action, device=matching[0])


class Esp32Controller:
    """Persist local ESP32 settings and control only explicitly enabled outputs."""

    def __init__(self, config_path: Path):
        self.config_path = Path(config_path)
        self._lock = threading.RLock()
        self._config = self._load()

    @property
    def connection(self) -> tuple[str, str]:
        with self._lock:
            return self._config["url"], self._config["token"]

    @property
    def devices(self) -> tuple[Esp32Device, ...]:
        with self._lock:
            return tuple(self._config["devices"])

    def _load(self) -> dict:
        if not self.config_path.exists():
            return {"url": "", "token": "", "devices": []}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("la configuración no es un objeto")
            url = validate_esp32_url(raw.get("url", "")) if raw.get("url") else ""
            token = validate_esp32_token(raw.get("token", "")) if raw.get("token") else ""
            devices = self._validated_devices(raw.get("devices", []))
            return {"url": url, "token": token, "devices": devices}
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as ex:
            log.warning("No pude leer la configuración ESP32 %s: %s", self.config_path, ex)
            return {"url": "", "token": "", "devices": []}

    @staticmethod
    def _validated_devices(values: object) -> list[Esp32Device]:
        if not isinstance(values, list):
            raise ValueError("la lista de dispositivos ESP32 no es válida")
        devices = []
        seen = set()
        for value in values:
            if not isinstance(value, dict):
                continue
            device_id, name = value.get("device_id"), value.get("name")
            if (
                not isinstance(device_id, str)
                or device_id not in _DEVICE_IDS
                or device_id in seen
                or not isinstance(name, str)
                or not name.strip()
            ):
                continue
            devices.append(Esp32Device(device_id, name.strip()[:80]))
            seen.add(device_id)
        return devices

    def _write(self, config: dict):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.config_path.parent, 0o700)
        temporary = self.config_path.with_suffix(self.config_path.suffix + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(
                    {
                        "version": 1,
                        "url": config["url"],
                        "token": config["token"],
                        "devices": [
                            {"device_id": device.device_id, "name": device.name}
                            for device in config["devices"]
                        ],
                    },
                    output,
                    ensure_ascii=False,
                    indent=2,
                )
                output.flush()
                os.fsync(output.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, self.config_path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def save_connection(self, url: str, token: str):
        normalized_url = validate_esp32_url(url)
        normalized_token = validate_esp32_token(token)
        with self._lock:
            updated = {**self._config, "url": normalized_url, "token": normalized_token}
            self._write(updated)
            self._config = updated

    def save_devices(self, devices: list[Esp32Device]):
        validated = self._validated_devices(
            [{"device_id": device.device_id, "name": device.name} for device in devices]
        )
        if len(validated) != len(devices):
            raise ValueError("Hay un dispositivo ESP32 inválido o repetido.")
        with self._lock:
            updated = {**self._config, "devices": validated}
            self._write(updated)
            self._config = updated

    def disconnect(self):
        with self._lock:
            updated = {"url": "", "token": "", "devices": []}
            self._write(updated)
            self._config = updated

    @staticmethod
    def _api_request(url: str, token: str, endpoint: str, method: str = "GET", payload: dict | None = None):
        body = urlencode(payload).encode("ascii") if payload is not None else None
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if payload is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = Request(f"{url.rstrip('/')}{endpoint}", data=body, headers=headers, method=method)
        try:
            with _HTTP.open(request, timeout=4) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as ex:
            if ex.code == 401:
                raise Esp32Error("El token local del ESP32 no coincide.") from ex
            if ex.code == 404:
                raise Esp32Error("El sketch del ESP32 no tiene la integración local de Sintia.") from ex
            raise Esp32Error(f"El ESP32 respondió con el error HTTP {ex.code}.") from ex
        except (URLError, TimeoutError, OSError) as ex:
            log.warning("No pude conectar con el ESP32 local: %s", ex)
            raise Esp32Error("No pude conectar con el ESP32. Revisa la IP y que ambos estén en la misma red.") from ex
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise Esp32Error("La respuesta del ESP32 es demasiado grande.")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as ex:
            raise Esp32Error("El ESP32 devolvió una respuesta que no pude leer.") from ex

    def discover_devices(self, url: str, token: str) -> list[Esp32Device]:
        normalized_url = validate_esp32_url(url)
        normalized_token = validate_esp32_token(token)
        response = self._api_request(
            normalized_url,
            normalized_token,
            "/api/sintia/devices",
        )
        values = response.get("devices") if isinstance(response, dict) else None
        if not isinstance(values, list):
            raise Esp32Error("El ESP32 devolvió una lista de dispositivos inválida.")
        devices = []
        seen = set()
        for value in values:
            if not isinstance(value, dict):
                continue
            device_id, name = value.get("id"), value.get("name")
            if (
                not isinstance(device_id, str)
                or device_id not in _DEVICE_IDS
                or device_id in seen
                or not isinstance(name, str)
                or not name.strip()
            ):
                continue
            devices.append(Esp32Device(device_id, name.strip()[:80]))
            seen.add(device_id)
        if not devices:
            raise Esp32Error("No encontré salidas compatibles en el ESP32.")
        return devices

    def control_device(self, device_id: str, action: str):
        if device_id not in _DEVICE_IDS:
            raise ValueError("El identificador del dispositivo ESP32 no es válido.")
        if action not in {"turn_on", "turn_off"}:
            raise ValueError("La acción del dispositivo no es válida.")
        with self._lock:
            url, token = self._config["url"], self._config["token"]
            configured = {device.device_id for device in self._config["devices"]}
        if device_id not in configured:
            raise Esp32Error("Ese dispositivo no está habilitado en Sintia.")
        if not url or not token:
            raise Esp32Error("Conecta el ESP32 desde Ajustes antes de usar sus dispositivos.")
        self._api_request(
            url,
            token,
            "/api/sintia/control",
            method="POST",
            payload={"id": device_id, "state": "on" if action == "turn_on" else "off"},
        )
