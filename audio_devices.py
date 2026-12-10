"""Выбор устройства записи для голосового канала БТ-7274.

Модуль не зависит от PySide6 и тяжёлых библиотек: sounddevice импортируется
только внутри функций. Это позволяет использовать его и в лаунчере, и в агенте.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

AUTO_KEY = "auto"

_VIRTUAL_RE = re.compile(
    r"(?:stereo\s*mix|стерео\s*микшер|line\s*input|лин\.?\s*вход|"
    r"what\s*u\s*hear|virtual|vb-audio|cable|loopback|переназначение|"
    r"первичный\s+драйвер)",
    re.IGNORECASE,
)

# Предпочитаем MME: он наиболее совместим с разными гарнитурами и веб-камерами.
_HOSTAPI_PRIORITY = {
    "MME": 0,
    "Windows DirectSound": 1,
    "Windows WASAPI": 2,
    "Windows WDM-KS": 3,
}


@dataclass(frozen=True)
class InputDevice:
    """Одно устройство записи, доступное через sounddevice."""

    key: str
    index: int
    name: str
    hostapi: str
    channels: int
    default_samplerate: int

    @property
    def label(self) -> str:
        if self.hostapi:
            return f"{self.name} [{self.hostapi}]"
        return self.name


def _sounddevice() -> Any:
    import sounddevice as sd

    return sd


def _hostapi_names(sd: Any) -> list[str]:
    try:
        return [str(api.get("name") or "") for api in sd.query_hostapis()]
    except Exception:
        return []


def _device_key(name: str, hostapi: str) -> str:
    return f"{name}|{hostapi}"


def _normalize_name(value: str) -> str:
    return " ".join(str(value or "").replace("ё", "е").casefold().split()).strip()


def _hostapi_rank(device: InputDevice) -> int:
    return _HOSTAPI_PRIORITY.get(device.hostapi, 10)


def list_input_devices() -> list[InputDevice]:
    """Возвращает все доступные устройства записи без дублей."""
    sd = _sounddevice()
    hostapis = _hostapi_names(sd)
    result: list[InputDevice] = []
    seen: set[str] = set()
    try:
        raw_devices = sd.query_devices()
    except Exception:
        return result
    for index, info in enumerate(raw_devices):
        try:
            channels = int(info.get("max_input_channels") or 0)
        except (TypeError, ValueError):
            channels = 0
        if channels <= 0:
            continue
        name = " ".join(str(info.get("name") or "").split()).strip()
        if not name:
            continue
        try:
            api_index = int(info.get("hostapi") or 0)
        except (TypeError, ValueError):
            api_index = 0
        hostapi = hostapis[api_index] if 0 <= api_index < len(hostapis) else ""
        key = _device_key(name, hostapi)
        if key in seen:
            continue
        seen.add(key)
        try:
            rate = int(round(float(info.get("default_samplerate") or 0)))
        except (TypeError, ValueError):
            rate = 0
        result.append(
            InputDevice(
                key=key,
                index=index,
                name=name,
                hostapi=hostapi,
                channels=channels,
                default_samplerate=rate,
            )
        )
    result.sort(key=lambda device: (device.index, _hostapi_rank(device)))
    return result


def is_virtual_name(name: str) -> bool:
    """Похоже ли устройство на виртуальный кабель/микшер, а не на микрофон."""
    return bool(_VIRTUAL_RE.search(str(name or "")))


def communications_microphone_name() -> str:
    """Имя микрофона, выбранного в Windows как устройство связи."""
    if os.name != "nt":
        return ""
    try:
        from pycaw.constants import EDataFlow, ERole
        from pycaw.pycaw import AudioUtilities

        enumerator = AudioUtilities.GetDeviceEnumerator()
        endpoint = enumerator.GetDefaultAudioEndpoint(
            EDataFlow.eCapture.value,
            ERole.eCommunications.value,
        )
        device = AudioUtilities.CreateDevice(endpoint)
        return " ".join(str(device.FriendlyName or "").split()).strip()
    except Exception:
        return ""


def default_input_index() -> int | None:
    """Индекс устройства записи, которое Windows считает основным."""
    sd = _sounddevice()
    try:
        info = sd.query_devices(kind="input")
        return int(info["index"])
    except Exception:
        pass
    try:
        value = sd.default.device[0]
        if value is not None and int(value) >= 0:
            return int(value)
    except Exception:
        pass
    return None


def _match_device(devices: list[InputDevice], name: str) -> InputDevice | None:
    wanted = _normalize_name(name)
    if not wanted:
        return None
    exact = [device for device in devices if _normalize_name(device.name) == wanted]
    if exact:
        return sorted(exact, key=_hostapi_rank)[0]
    partial = [
        device
        for device in devices
        if wanted in _normalize_name(device.name)
        or _normalize_name(device.name) in wanted
    ]
    if partial:
        return sorted(partial, key=_hostapi_rank)[0]
    return None


def _fallback_device(devices: list[InputDevice]) -> InputDevice | None:
    """Первый физический микрофон, если системный выбор не сработал."""
    for device in devices:
        if not is_virtual_name(device.name):
            return device
    return devices[0] if devices else None


def resolve_input_device(setting: str | None = None) -> tuple[int | None, str]:
    """Превращает настройку в индекс sounddevice и человекочитаемую подпись.

    ``auto`` означает: сначала микрофон связи Windows, затем системный микрофон.
    Если сохранённое устройство пропало, возвращается безопасный резерв.
    """
    devices = list_input_devices()
    wanted = str(setting or AUTO_KEY).strip()
    if wanted and wanted != AUTO_KEY:
        for device in devices:
            if device.key == wanted:
                return device.index, device.label
        match = _match_device(devices, wanted)
        if match is not None:
            return match.index, match.label
        if wanted.isdigit():
            index = int(wanted)
            for device in devices:
                if device.index == index:
                    return index, device.label

    communications_name = communications_microphone_name()
    if communications_name:
        match = _match_device(devices, communications_name)
        if match is not None:
            return match.index, match.label

    default_index = default_input_index()
    if default_index is not None:
        for device in devices:
            if device.index == default_index:
                # Если Windows подставил виртуальный кабель, а рядом есть
                # настоящий микрофон — лучше сразу взять физический.
                if is_virtual_name(device.name):
                    fallback = _fallback_device(devices)
                    if fallback is not None:
                        return fallback.index, fallback.label
                return device.index, device.label

    fallback = _fallback_device(devices)
    if fallback is not None:
        return fallback.index, fallback.label
    return None, "системное устройство по умолчанию"


def input_choices() -> list[tuple[str, str]]:
    """Список для выпадающего меню настроек."""
    choices: list[tuple[str, str]] = [
        (AUTO_KEY, "Автоматически (гарнитура / система)")
    ]
    for device in list_input_devices():
        choices.append((device.key, device.label))
    return choices


def device_label(setting: str | None = None) -> str:
    """Подпись выбранного устройства без открытия потока."""
    _, label = resolve_input_device(setting)
    return label
