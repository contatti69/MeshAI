"""API HTTP dell'hub: OpenAI-compatibile (`/v1`) e interna (`/api`)."""

from __future__ import annotations

from .app import create_hub_app
from .control import create_control_app

__all__ = ["create_hub_app", "create_control_app"]
