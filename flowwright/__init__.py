"""Flowwright: static validation and execution for declarative Flows.

The core knows Flow, Step, Action and evidence. It does not know the engine, images,
logs, UI or project paths; those are project-registered Actions.
"""

from .api import API_VERSION, PUBLIC_MODULES, PUBLIC_SYMBOLS

__version__ = "0.4.0"

__all__ = ["__version__", "API_VERSION", "PUBLIC_MODULES", "PUBLIC_SYMBOLS"]
