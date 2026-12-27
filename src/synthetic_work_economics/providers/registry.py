"""Model registry separating discovered model identity from pricing assumptions."""

from __future__ import annotations

from ..models import ModelCostProfile, ModelIdentity


class ModelRegistry:
    """In-memory registry storing discovered models and optional cost profiles.

    Model discovery never requires pricing configuration, and rediscovering a
    model preserves any existing user-configured ModelCostProfile.
    """

    def __init__(self) -> None:
        self._identities: dict[tuple[str, str], ModelIdentity] = {}
        self._profiles: dict[tuple[str, str], ModelCostProfile] = {}

    @staticmethod
    def _key(provider: str, model_name: str) -> tuple[str, str]:
        return (provider.strip(), model_name.strip())

    def register_model(self, identity: ModelIdentity) -> None:
        key = self._key(identity.provider, identity.model_name)
        self._identities[key] = identity

    def register_models(self, identities: list[ModelIdentity]) -> int:
        for identity in identities:
            self.register_model(identity)
        return len(identities)

    def set_cost_profile(self, profile: ModelCostProfile) -> None:
        key = self._key(profile.model_identity.provider, profile.model_identity.model_name)
        if key not in self._identities:
            self._identities[key] = profile.model_identity
        self._profiles[key] = profile

    def get_identity(self, provider: str, model_name: str) -> ModelIdentity | None:
        return self._identities.get(self._key(provider, model_name))

    def get_cost_profile(self, provider: str, model_name: str) -> ModelCostProfile | None:
        return self._profiles.get(self._key(provider, model_name))

    def list_models(self, provider: str | None = None) -> list[ModelIdentity]:
        if provider is None:
            return list(self._identities.values())
        return [ident for (prov, _), ident in self._identities.items() if prov == provider]
