"""Starts a real Home Assistant core with this integration in it, shared by the tests."""

import os
import pathlib
import shutil
from unittest.mock import MagicMock

if not hasattr(os, "fchmod"):
    os.fchmod = lambda *a: None  # Windows

from homeassistant import config_entries, loader
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import (
    area_registry, category_registry, device_registry, entity, entity_registry,
    floor_registry, frame, issue_registry, label_registry, restore_state, translation,
)

SRC = pathlib.Path(__file__).parent.parent / "custom_components"


async def boot(work):
    cfg = pathlib.Path(work)
    shutil.copytree(SRC, cfg / "custom_components", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    hass = HomeAssistant(str(cfg))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    entity.async_setup(hass)
    translation.async_setup(hass)
    for mod in (frame, device_registry):
        if hasattr(mod, "async_setup"):  # newer Home Assistant
            mod.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    for reg in (area_registry, category_registry, device_registry, entity_registry,
                floor_registry, issue_registry, label_registry, restore_state):
        await reg.async_load(hass)
    hass.config.components.add("http")  # media_player only needs it for artwork
    hass.http = MagicMock()
    hass.set_state(CoreState.running)
    return hass
