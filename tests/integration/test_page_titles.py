"""Sidebar titles follow the language of the Home Assistant system, and the panel follows a change of it."""
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE
from homeassistant.setup import async_setup_component

from custom_components.friday import labels_panel, page_titles
from custom_components.friday.const import DOMAIN


def panel(hass):
    return hass.data["frontend_panels"][labels_panel.PANEL_URL_PATH]


def test_title_follows_the_system_language():
    assert page_titles.page_title("labels", "pt-BR") == "Rótulos de voz"
    assert page_titles.page_title("labels", "pt") == "Rótulos de voz"
    assert page_titles.page_title("labels", "de") == "Voice clip labels"


async def test_title_changes_with_the_system_language(hass):
    hass.config.language = "en"
    assert await async_setup_component(hass, DOMAIN, {})
    assert panel(hass).sidebar_title == "Voice clip labels"
    await hass.config.async_update(language="pt-BR")
    await hass.async_block_till_done()
    assert panel(hass).sidebar_title == "Rótulos de voz"
    assert panel(hass).require_admin is True
    await hass.config.async_update(language="en")
    await hass.async_block_till_done()
    assert panel(hass).sidebar_title == "Voice clip labels"


async def test_the_listener_is_registered_once(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    before = hass.bus.async_listeners().get(EVENT_CORE_CONFIG_UPDATE, 0)
    await page_titles.async_register_page(
        hass, page="labels", url_path=labels_panel.PANEL_URL_PATH, webcomponent=labels_panel.PANEL_WEBCOMPONENT,
        script="friday-labels.js", icon=labels_panel.PANEL_ICON, version="1")
    assert hass.bus.async_listeners().get(EVENT_CORE_CONFIG_UPDATE, 0) == before
