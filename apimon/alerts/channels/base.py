from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox


@dataclass
class DeliveryResult:
    success: bool
    response_status: int | None = None
    error: str | None = None
    provider_message_id: str | None = None


class AlertChannel(ABC):
    """Plugin interface for alert channels. New channels register without touching core."""

    channel_type: str = "base"

    @abstractmethod
    async def send(
        self,
        config: dict[str, Any],
        payload: dict[str, Any],
        settings: Settings,
        secret_box: SecretBox | None = None,
        *,
        product_name: str = "APIMon",
    ) -> DeliveryResult:
        raise NotImplementedError

    @abstractmethod
    async def send_test(
        self,
        config: dict[str, Any],
        settings: Settings,
        secret_box: SecretBox | None = None,
    ) -> DeliveryResult:
        raise NotImplementedError
