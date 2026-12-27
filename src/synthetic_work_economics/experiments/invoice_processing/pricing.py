"""Human-readable illustrative token pricing for practice demonstrations only."""

from __future__ import annotations

from decimal import Decimal
import re

from ...models import ModelCostProfile, ModelIdentity


ILLUSTRATIVE_RATES = {
    "qwen2515b": (Decimal("0.10"), Decimal("0.30")),
    "qwen257b": (Decimal("0.50"), Decimal("1.50")),
    "gemma31b": (Decimal("0.10"), Decimal("0.30")),
    "gemma34b": (Decimal("0.25"), Decimal("0.75")),
    "ministral33b": (Decimal("0.25"), Decimal("0.75")),
    "ministral38b": (Decimal("0.50"), Decimal("1.50")),
}

MODEL_ALIASES = {
    "qwen2515b": "qwen2515b", "qwen257b": "qwen257b",
    "gemma31b": "gemma31b", "gemma34b": "gemma34b",
    "ministral33b": "ministral33b", "ministral38b": "ministral38b",
}


def illustrative_profile(identity: ModelIdentity, *, custom: tuple[Decimal, Decimal] | None = None) -> ModelCostProfile | None:
    """Return a configured illustrative profile only for an explicit match."""
    if custom is None:
        normalized = identity.model_name.replace(":", " ").replace("-", " ").lower()
        compact = re.sub(r"[^a-z0-9]", "", normalized)
        canonical = MODEL_ALIASES.get(compact, compact)
        rates = next((value for name, value in ILLUSTRATIVE_RATES.items() if name in canonical), None)
    else:
        rates = custom
    if rates is None:
        return None
    rate_source = "user-defined" if custom is not None else "preset"
    notes = "Researcher-entered illustrative practice assumption; not vendor pricing or measured local expenditure." if custom is not None else "Static Illustrative practice mapping; not vendor pricing or measured local expenditure."
    return ModelCostProfile(
        model_identity=identity, currency="USD", input_rate_per_million_tokens=rates[0],
        output_rate_per_million_tokens=rates[1], rate_source=rate_source,
        is_illustrative=True, notes=notes,
    )
