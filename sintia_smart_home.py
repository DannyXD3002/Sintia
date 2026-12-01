"""Optional Home Assistant controls for configured lights."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import threading
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

log = logging.getLogger("sintia")

_ENTITY_ID = re.compile(r"^light\.[a-z0-9_]+$")
_LIGHT_WORD = re.compile(r"\b(?:luz|luces|lampara|lamparas|bombillo|bombillos|foco|focos|iluminacion)\b")
_TURN_ON = re.compile(r"\b(?:enciende|encender|enciendan|prende|prender|prendan|activa|activar)\b")
_TURN_OFF = re.compile(r"\b(?:apaga|apagar|apaguen|desactiva|desactivar)\b")
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, _request, _response, _code, _message, _headers, _new_url):
        return None


_HTTP = build_opener(ProxyHandler({}), _NoRedirectHandler())


def _open_url(request: Request, timeout: int):
    return _HTTP.open(request, timeout=timeout)


class HomeAssistantError(RuntimeError):
    """A safe, user-facing Home Assistant connection or command error."""


@dataclass(frozen=True)
class LightDevice:
    entity_id: str
    name: str


@dataclass(frozen=True)
class LightCommand:
    action: str
    device: LightDevice | None = None
    response: str | None = None


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.casefold())
    return " ".join(
        "".join(char for char in normalized if unicodedata.category(char) != "Mn").split()
    )


def _is_local_host(host: str) -> bool:
    normalized = host.rstrip(".").casefold()
    if normalized in {"localhost", "homeassistant"} or normalized.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def validate_home_assistant_url(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("La dirección de Home Assistant debe ser texto.")
    url = value.strip().rstrip("/")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as ex:
        raise ValueError("La dirección de Home Assistant no es válida.") from ex
    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Usa una dirección http:// o https:// válida, sin usuario ni contraseña.")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("El puerto de Home Assistant no es válido.")
    if parsed.scheme == "http" and not _is_local_host(hostname):
        raise ValueError("Para una dirección fuera de tu red local, usa HTTPS para proteger el token.")
    return url


def _validate_token(value: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError("El token de Home Assistant no es válido.")
    token = value.strip()
    if allow_empty and not token:
        return ""
    if (
        not token
        or len(token) > 4096
        or any(not 33 <= ord(char) <= 126 for char in token)
    ):
        raise ValueError("Ingresa un token de Home Assistant válido.")
    return token


def parse_light_command(text: str, devices: tuple[LightDevice, ...]) -> LightCommand | None:
    normalized = _normalize_text(text)
    turn_on = bool(_TURN_ON.search(normalized))
    turn_off = bool(_TURN_OFF.search(normalized))
    if turn_on == turn_off:
        return None

    matching = [
        device for device in devices
        if _normalize_text(device.name) and _normalize_text(device.name) in normalized
    ]
    mentions_light = bool(_LIGHT_WORD.search(normalized))
    if not matching and not mentions_light:
        return None

    action = "turn_on" if turn_on else "turn_off"
    if not devices:
        return LightCommand(action, response="Todavía no tengo luces configuradas. Abre Ajustes para conectarlas.")

    if matching:
        longest_name = max(len(_normalize_text(device.name)) for device in matching)
        matching = [
            device for device in matching
            if len(_normalize_text(device.name)) == longest_name
        ]
    elif len(devices) == 1:
        matching = [devices[0]]

    if len(matching) != 1:
        names = ", ".join(device.name for device in devices)
        return LightCommand(
            action,
            response=f"¿Cuál luz quieres {'encender' if turn_on else 'apagar'}? Tengo: {names}.",
        )
    return LightCommand(action, device=matching[0])


class HomeAssistantController:
    """Persist Home Assistant credentials and control only configured light entities."""

    def __init__(self, config_path: Path):
        self.config_path = Path(config_path)
        self._lock = threading.RLock()
        self._config = self._load()

    @property
    def devices(self) -> tuple[LightDevice, ...]:
        with self._lock:
            return tuple(self._config["lights"])

    @property
    def connection(self) -> tuple[str, str]:
        with self._lock:
            return self._config["url"], self._config["token"]

    def _load(self) -> dict:
        if not self.config_path.exists():
            return {"url": "", "token": "", "lights": []}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("la configuración no es un objeto")
            url = validate_home_assistant_url(raw.get("url", "")) if raw.get("url") else ""
            token = _validate_token(raw.get("token", ""), allow_empty=True)
            lights = self._validated_lights(raw.get("lights", []))
            return {"url": url, "token": token, "lights": lights}
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as ex:
            log.warning("No pude leer la configuración de dispositivos %s: %s", self.config_path, ex)
            return {"url": "", "token": "", "lights": []}

    @staticmethod
    def _validated_lights(values: object) -> list[LightDevice]:
        if not isinstance(values, list):
            raise ValueError("la lista de luces no es válida")
        devices = []
        seen = set()
        for value in values:
            if not isinstance(value, dict):
                continue
            entity_id = value.get("entity_id")
            name = value.get("name")
            if (
                not isinstance(entity_id, str)
                or not _ENTITY_ID.fullmatch(entity_id)
                or entity_id in seen
                or not isinstance(name, str)
                or not name.strip()
            ):
                continue
            devices.append(LightDevice(entity_id=entity_id, name=name.strip()[:80]))
            seen.add(entity_id)
        return devices

    def _write(self, config: dict):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.config_path.parent, 0o700)
        temporary = self.config_path.with_suffix(self.config_path.suffix + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(
                    {
                        "version": 1,
                        "url": config["url"],
                        "token": config["token"],
                        "lights": [
                            {"entity_id": device.entity_id, "name": device.name}
                            for device in config["lights"]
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
        normalized_url = validate_home_assistant_url(url)
        normalized_token = _validate_token(token)
        with self._lock:
            updated = {**self._config, "url": normalized_url, "token": normalized_token}
            self._write(updated)
            self._config = updated

    def disconnect(self):
        with self._lock:
            updated = {"url": "", "token": "", "lights": []}
            self._write(updated)
            self._config = updated

    def save_lights(self, devices: list[LightDevice]):
        validated = self._validated_lights(
            [{"entity_id": device.entity_id, "name": device.name} for device in devices]
        )
        if len(validated) != len(devices):
            raise ValueError("Hay una luz inválida o repetida en la lista.")
        with self._lock:
            updated = {**self._config, "lights": validated}
            self._write(updated)
            self._config = updated

    @staticmethod
    def _api_request(url: str, token: str, endpoint: str, method: str = "GET", payload: dict | None = None):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            f"{url.rstrip('/')}{endpoint}",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method=method,
        )
        try:
            with _open_url(request, timeout=8) as response:
                if method == "POST":
                    return None
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as ex:
            if ex.code == 401:
                raise HomeAssistantError("El token de Home Assistant no es válido.") from ex
            if ex.code == 403:
                raise HomeAssistantError("Home Assistant no autorizó el control de esta luz.") from ex
            raise HomeAssistantError(f"Home Assistant respondió con el error {ex.code}.") from ex
        except (URLError, TimeoutError, OSError) as ex:
            log.warning("No pude conectar con Home Assistant: %s", ex)
            raise HomeAssistantError("No pude conectar con Home Assistant. Revisa la dirección y la red.") from ex
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise HomeAssistantError("La respuesta de Home Assistant es demasiado grande.")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as ex:
            raise HomeAssistantError("Home Assistant devolvió una respuesta que no pude leer.") from ex

    def discover_lights(self, url: str | None = None, token: str | None = None) -> list[LightDevice]:
        if url is None or token is None:
            with self._lock:
                url, token = self._config["url"], self._config["token"]
        url = validate_home_assistant_url(url)
        if not token:
            raise HomeAssistantError("Ingresa un token de Home Assistant en Ajustes.")
        states = self._api_request(url, token, "/api/states")
        if not isinstance(states, list):
            raise HomeAssistantError("Home Assistant devolvió una lista de dispositivos inválida.")
        devices = []
        for state in states:
            if not isinstance(state, dict):
                continue
            entity_id = state.get("entity_id")
            if not isinstance(entity_id, str) or not _ENTITY_ID.fullmatch(entity_id):
                continue
            attributes = state.get("attributes")
            name = attributes.get("friendly_name") if isinstance(attributes, dict) else None
            devices.append(LightDevice(entity_id, name.strip()[:80] if isinstance(name, str) and name.strip() else entity_id))
        return sorted(devices, key=lambda device: device.name.casefold())

    def control_light(self, entity_id: str, action: str):
        if action not in {"turn_on", "turn_off"}:
            raise ValueError("La acción de luz no es válida.")
        if not _ENTITY_ID.fullmatch(entity_id):
            raise ValueError("El identificador de luz no es válido.")
        with self._lock:
            url, token = self._config["url"], self._config["token"]
            configured = {device.entity_id for device in self._config["lights"]}
        if entity_id not in configured:
            raise HomeAssistantError("Esa luz no está configurada en Sintia.")
        if not url or not token:
            raise HomeAssistantError("Conecta Home Assistant desde Ajustes antes de usar las luces.")
        self._api_request(
            url,
            token,
            f"/api/services/light/{action}",
            method="POST",
            payload={"entity_id": entity_id},
        )
