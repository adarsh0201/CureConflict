"""
Phase A10.2 & A10.4 — Extensible Provider Registry.

Allows providers to be registered, enabled, disabled, health-checked, or added
without modifying the central research orchestrator.
"""
from __future__ import annotations

from conflict_corridor.models import ExternalSourceProvider, ProviderHealthStatus
from conflict_corridor.providers.acled import ACLEDConnector
from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.gdelt import GDELTDocConnector
from conflict_corridor.providers.news_api import NewsAPIConnector
from conflict_corridor.providers.ucdp import UCDPConnector
from conflict_corridor.providers.un_sources import UNDigitalLibraryConnector
from conflict_corridor.providers.world_bank import WorldBankConnector


class ProviderRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, BaseProviderConnector] = {}
        for conn in (
            GDELTDocConnector(),
            ACLEDConnector(),
            UCDPConnector(),
            UNDigitalLibraryConnector(),
            NewsAPIConnector(),
            WorldBankConnector(),
        ):
            self.register(conn)

    def register(self, connector: BaseProviderConnector) -> None:
        self._connectors[connector.provider_id] = connector

    def get(self, provider_id: str) -> BaseProviderConnector | None:
        return self._connectors.get(provider_id)

    def all_connectors(self) -> list[BaseProviderConnector]:
        return list(self._connectors.values())

    def provider_ids(self) -> list[str]:
        return list(self._connectors.keys())


_REGISTRY = ProviderRegistry()


def get_provider_registry() -> ProviderRegistry:
    return _REGISTRY


def sync_provider_registry_to_db() -> list[ExternalSourceProvider]:
    """Ensure all registered connectors have a persistent ExternalSourceProvider row."""
    rows: list[ExternalSourceProvider] = []
    for conn in _REGISTRY.all_connectors():
        defaults = conn.registry_defaults()
        if not conn.has_credentials():
            defaults["health_status"] = ProviderHealthStatus.CREDENTIALS_MISSING
        obj, created = ExternalSourceProvider.objects.get_or_create(
            provider_id=conn.provider_id,
            defaults=defaults,
        )
        if not created:
            if not conn.has_credentials() and obj.health_status != ProviderHealthStatus.DISABLED:
                obj.health_status = ProviderHealthStatus.CREDENTIALS_MISSING
                obj.save(update_fields=["health_status", "updated_at"])
        rows.append(obj)
    return rows
