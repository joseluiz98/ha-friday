"""Sidebar titles of the admin-only pages, in the language of the Home Assistant system.

Home Assistant does not translate the sidebar title of a custom integration for each person. So the title follows the
system language, and a panel is registered again when that language changes. The texts of a page follow the person
who looks at it (frontend/i18n.js). Only titles live here: a page's own texts stay in its own files.
"""

from __future__ import annotations

from homeassistant.components import frontend, panel_custom
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE
from homeassistant.core import Event, HomeAssistant

from .const import DOMAIN

STATIC_URL = "/friday_frontend"  # the folder the dashboard cards and the pages are served from

# English first, then pt-BR. A page with no title here cannot be registered.
TITLES: dict[str, dict[str, str]] = {
    "labels": {"en": "Voice clip labels", "pt-BR": "Rótulos de voz"},
    "system_ota": {"en": "System OTA", "pt-BR": "System OTA"},  # a product name: the same in both
}

# url_path -> the listener of that page, so a page is listened to once
_LISTENERS_KEY = f"{DOMAIN}_page_title_listeners"


def text_language(language: str) -> str:
    """The language of our texts for a Home Assistant language: any Portuguese is pt-BR, any other is English."""
    return "pt-BR" if language.split("-")[0].lower() == "pt" else "en"


def page_title(page: str, language: str) -> str:
    return TITLES[page][text_language(language)]


async def _register(hass: HomeAssistant, *, page: str, url_path: str, webcomponent: str, script: str,
                    icon: str, version: str) -> None:
    """Replaces the panel with one titled in the current system language (admin only)."""
    if url_path in hass.data.get("frontend_panels", {}):
        frontend.async_remove_panel(hass, url_path, warn_if_unknown=False)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=url_path,
        webcomponent_name=webcomponent,
        # the version is in the path: the imports of the module are relative, so they follow it (a cached old one stays old)
        module_url=f"{STATIC_URL}/{version}/{script}",
        sidebar_title=page_title(page, hass.config.language),
        sidebar_icon=icon,
        require_admin=True,
    )


async def async_register_page(hass: HomeAssistant, *, page: str, url_path: str, webcomponent: str, script: str,
                              icon: str, version: str) -> None:
    """Registers the page and listens for a change of the system language. Called once per page at setup.

    The listener lives as long as Home Assistant runs, like the panel itself: the panel is set up with the domain,
    not with a config entry, so an entry that unloads does not remove it.
    """
    listeners = hass.data.setdefault(_LISTENERS_KEY, {})
    if url_path in listeners:
        return
    args = {"page": page, "url_path": url_path, "webcomponent": webcomponent, "script": script,
            "icon": icon, "version": version}
    await _register(hass, **args)

    async def _on_core_config_update(event: Event) -> None:
        if "language" in event.data:
            await _register(hass, **args)

    listeners[url_path] = hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, _on_core_config_update)
