"""Updates from descriptors: the OTA entities of the satellite and the server."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .entity import FridayEntity, setup_platform
from .page_titles import text_language

SUMMARY_MAX = 255  # HA's limit for release_summary; async_release_notes has the full text
SYSTEM_KEY = "system"  # the System OTA of a satellite: its state has `notes`, a list of changes, not a text
NOTE_WORDS = {"en": {"security": "security", "new": "new"}, "pt-BR": {"security": "segurança", "new": "novo"}}
# the image that the server is built on: a part of it is no package. The words of the System OTA page
BASE_IMAGE = {"en": "- Base of the system: {name}, new version {new}",
              "pt-BR": "- Base do sistema: {name}, versão nova {new}"}


async def async_setup_entry(hass, entry, async_add_entities):
    setup_platform(hass, entry, async_add_entities, "update", FridayUpdate)


def _plain(value: Any) -> str:
    """Package data as text: one line, and nothing that Markdown or HTML would read (`~` strikes through)."""
    return re.sub(r"([\\`*_~<>\[\]&|])", r"\\\1", " ".join(str(value).split()))


def notes_text(notes: Any, language: str) -> str | None:
    """`- openssl 3.5.9 → 3.5.10 (security)`, one line for each change, in the language of the system."""
    words = NOTE_WORDS[text_language(language)]
    lines = []
    for note in notes if isinstance(notes, list) else []:
        if not isinstance(note, dict) or not note.get("name") or not note.get("new"):
            continue
        if note.get("where") == "image" and not note.get("old"):
            lines.append(BASE_IMAGE[text_language(language)].format(name=_plain(note["name"]), new=_plain(note["new"])))
            continue
        old = f"{_plain(note['old'])} → " if note.get("old") else ""
        tags = [words["new"]] * (not old) + [words["security"]] * (note.get("security") is True)
        lines.append(f"- {_plain(note['name'])} {old}{_plain(note['new'])}" + (f" ({', '.join(tags)})" if tags else ""))
    return "\n".join(lines) or None


class FridayUpdate(FridayEntity, UpdateEntity):
    """State is `{installed, latest, in_progress, title, release_url, summary}` under the descriptor key."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS | UpdateEntityFeature.RELEASE_NOTES
    )

    def __init__(self, connection, descriptor) -> None:
        super().__init__(connection, descriptor)
        # 15/11: the OTA entities belong under Diagnostic; agents from before this release send no category
        self._attr_entity_category = self._attr_entity_category or EntityCategory.DIAGNOSTIC

    def _field(self, name: str) -> Any:
        value = self._value
        return value.get(name) if isinstance(value, dict) else None

    @property
    def available(self) -> bool:
        # before the server answered a satellite once, there is nothing true to show
        return super().available and (self.descriptor.key != SYSTEM_KEY or bool(self._field("installed")))

    @property
    def installed_version(self) -> str | None:
        return self._field("installed")

    @property
    def latest_version(self) -> str | None:
        return self._field("latest")

    @property
    def in_progress(self) -> bool:
        return bool(self._field("in_progress"))

    @property
    def title(self) -> str | None:
        return self._field("title")

    @property
    def release_url(self) -> str | None:
        return self._field("release_url")

    @property
    def release_summary(self) -> str | None:
        summary = self._field("summary")
        return summary[:SUMMARY_MAX] if isinstance(summary, str) else None

    async def async_release_notes(self) -> str | None:
        if self.descriptor.key == SYSTEM_KEY:
            return notes_text(self._field("notes"), self.hass.config.language)
        summary = self._field("summary")
        return summary if isinstance(summary, str) else None

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        if version is not None and version != self.latest_version:
            raise HomeAssistantError("only_latest")
        await self._connection.send("ota_install", key=self.descriptor.key)
