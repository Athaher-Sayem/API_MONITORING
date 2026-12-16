from __future__ import annotations

from apimon.alerts.channels.base import AlertChannel

_REGISTRY: dict[str, AlertChannel] = {}


def register_channel(channel: AlertChannel) -> None:
    _REGISTRY[channel.channel_type] = channel


def get_channel(channel_type: str) -> AlertChannel:
    _ensure_builtin_channels()
    if channel_type not in _REGISTRY:
        raise ValueError(f"Unknown alert channel type: {channel_type}")
    return _REGISTRY[channel_type]


def registered_channels() -> list[str]:
    _ensure_builtin_channels()
    return sorted(_REGISTRY)


_BUILTINS_LOADED = False


def _ensure_builtin_channels() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    from apimon.alerts.channels.email import EmailChannel
    from apimon.alerts.channels.webhook import WebhookChannel

    register_channel(EmailChannel())
    register_channel(WebhookChannel())
