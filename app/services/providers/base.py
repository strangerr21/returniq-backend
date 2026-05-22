"""Base provider interface for AI model providers."""

from abc import ABC, abstractmethod

from app.schemas.schemas import ReviewAnalysis, ReviewInput


class BaseProvider(ABC):
    """Abstract base class for all AI providers.

    Every provider must implement:
    - analyze_single: analyze one review
    - analyze_batch: analyze a batch of reviews
    - is_available: check if credentials/config are present
    """

    provider_id: str
    model_id: str
    display_name: str
    description: str

    @abstractmethod
    async def analyze_single(self, review: ReviewInput) -> ReviewAnalysis:
        """Analyze a single review and return structured analysis."""
        ...

    @abstractmethod
    async def analyze_batch(self, reviews: list[ReviewInput]) -> list[ReviewAnalysis]:
        """Analyze a batch of reviews and return structured analyses."""
        ...

    @classmethod
    @abstractmethod
    def is_available(cls) -> bool:
        """Check if this provider is configured and available (credentials exist)."""
        ...

    @classmethod
    @abstractmethod
    def get_model_info(cls) -> dict:
        """Return model metadata for the discovery endpoint."""
        ...
