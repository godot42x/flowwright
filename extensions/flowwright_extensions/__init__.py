"""Optional external adapters for Flowwright workspaces.

This package is intentionally separate from the `flowwright` distribution. The core
only knows Provider/Action/extension contracts; concrete third-party driver bridges live
here and are collected through a workspace's `extensions` block.
"""

from __future__ import annotations

__version__ = "0.2.0"
__all__ = ["__version__"]
