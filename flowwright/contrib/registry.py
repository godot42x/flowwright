from __future__ import annotations

from typing import Any

from flowwright.actions import ActionRegistry

from . import (
    file_actions,
    http_actions,
    image_actions,
    log_actions,
    process_actions,
    time_actions,
)

REGISTRY_VERSION = "flowwright-contrib-5"


def create_registry(options: Any = None) -> ActionRegistry:
    registry = ActionRegistry(REGISTRY_VERSION)
    file_actions.register(registry)
    process_actions.register(registry)
    http_actions.register(registry)
    time_actions.register(registry)
    log_actions.register(registry)
    image_actions.register(registry)
    return registry
