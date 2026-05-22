"""Provider registry — maps provider+model to concrete provider instances."""

import logging

from app.services.providers.base import BaseProvider
from app.services.providers.huggingface import HuggingFaceProvider
from app.services.providers.bedrock import BedrockProvider

logger = logging.getLogger(__name__)

# Default fallback — existing behavior
DEFAULT_PROVIDER = "hf"
DEFAULT_MODEL = "microsoft/Phi-4-mini-instruct:featherless-ai"

# Registry of all known providers. Add new providers here.
_PROVIDER_CLASSES: list[type[BaseProvider]] = [
    HuggingFaceProvider,
    BedrockProvider,
]


def get_provider(provider: str | None = None, model: str | None = None) -> BaseProvider:
    """Resolve a provider instance from provider ID and model ID.

    Falls back to HuggingFace/Phi-4 if no provider specified or if requested
    provider is unavailable.
    """
    target_provider = provider or DEFAULT_PROVIDER
    target_model = model or DEFAULT_MODEL

    for cls in _PROVIDER_CLASSES:
        if cls.provider_id == target_provider:
            if not cls.is_available():
                logger.warning(
                    f"Provider '{target_provider}' requested but not available. "
                    f"Falling back to default ({DEFAULT_PROVIDER})."
                )
                break
            instance = cls()
            # Allow model override within same provider family
            if target_model and target_model != cls.model_id:
                instance.model_id = target_model
            logger.info(f"Using provider: {cls.provider_id} | model: {instance.model_id}")
            return instance

    # Fallback to default (HuggingFace)
    default = HuggingFaceProvider()
    logger.info(f"Using default provider: {default.provider_id} | model: {default.model_id}")
    return default


def get_available_models() -> list[dict]:
    """Return list of all available (configured) models for the discovery endpoint."""
    models = []
    for cls in _PROVIDER_CLASSES:
        info = cls.get_model_info()
        if info["available"]:
            models.append(info)
    return models
