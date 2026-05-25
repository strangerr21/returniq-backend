"""HuggingFace provider — wraps the existing Phi-4 Mini Instruct logic."""

import asyncio
import json
import logging
import os

import httpx
from openai import AsyncOpenAI

from app.prompts.templates import BATCH_ANALYSIS_PROMPT, REVIEW_ANALYSIS_PROMPT
from app.schemas.schemas import AnalysisStatusEnum, ReviewAnalysis, ReviewInput
from app.services.providers.base import BaseProvider

logger = logging.getLogger(__name__)

HF_BASE_URL = "https://router.huggingface.co/v1"
HF_MODEL = "microsoft/Phi-4-mini-instruct:featherless-ai"

BATCH_SIZE = 5
MAX_CONCURRENT_BATCHES = 3
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0
CONFIDENCE_THRESHOLD = 0.5

VALID_CATEGORIES = {
    "sizing", "quality", "delivery", "packaging", "color_mismatch",
    "damaged_item", "positive", "neutral", "unknown",
}
VALID_SEVERITIES = {"low", "medium", "high"}
VALID_SENTIMENTS = {"positive", "neutral", "negative"}


def _parse_json_response(text: str) -> dict | list:
    """Extract JSON from a possibly wrapped response with sanitization."""
    import re

    text = text.strip()

    if text.startswith("```"):
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()

    text = re.sub(r",\s*([}\]])", r"\1", text)
    text = re.sub(r"(\{|,)\s*(\w+)\s*:", r'\1 "\2":', text)

    start_obj = text.find("{")
    start_arr = text.find("[")

    if start_arr != -1 and (start_obj == -1 or start_arr < start_obj):
        end = text.rfind("]") + 1
        text = text[start_arr:end]
    elif start_obj != -1:
        end = text.rfind("}") + 1
        text = text[start_obj:end]

    return json.loads(text)


def _sanitize_analysis(data: dict) -> dict:
    """Ensure analysis data conforms to allowed enums with confidence scoring."""
    category = data.get("category", "unknown").lower().strip().replace(" ", "_")
    if category not in VALID_CATEGORIES:
        category = "unknown"

    severity = data.get("severity", "medium").lower().strip()
    if severity not in VALID_SEVERITIES:
        severity = "medium"

    sentiment = data.get("sentiment", "negative").lower().strip()
    if sentiment not in VALID_SENTIMENTS:
        sentiment = "negative"

    confidence = data.get("confidence", 0.85)
    try:
        confidence = float(confidence)
        confidence = max(0.0, min(1.0, confidence))
    except (ValueError, TypeError):
        confidence = 0.5

    return {
        "category": category,
        "issue": str(data.get("issue", "unspecified issue"))[:255],
        "severity": severity,
        "sentiment": sentiment,
        "confidence": round(confidence, 2),
        "analysis_status": "success",
    }


def _fallback_analysis() -> ReviewAnalysis:
    return ReviewAnalysis(
        category="unknown",
        issue="analysis unavailable",
        severity="medium",
        sentiment="neutral",
        confidence=0.0,
        analysis_status=AnalysisStatusEnum.fallback,
    )


def _failed_analysis() -> ReviewAnalysis:
    return ReviewAnalysis(
        category="unknown",
        issue="analysis failed",
        severity="medium",
        sentiment="neutral",
        confidence=0.0,
        analysis_status=AnalysisStatusEnum.failed,
    )


class HuggingFaceProvider(BaseProvider):
    """HuggingFace Inference Router provider using OpenAI-compatible API."""

    provider_id = "hf"
    model_id = HF_MODEL
    display_name = "Microsoft / Phi-4 Mini Instruct"
    description = "Fast, lightweight model for review classification"

    @classmethod
    def is_available(cls) -> bool:
        token = os.getenv("HF_TOKEN", "").strip()
        return bool(token)

    @classmethod
    def get_model_info(cls) -> dict:
        return {
            "provider": cls.provider_id,
            "model": cls.model_id,
            "display_name": cls.display_name,
            "description": cls.description,
            "available": cls.is_available(),
        }

    def _get_client(self, http_client: httpx.AsyncClient) -> AsyncOpenAI:
        api_key = os.getenv("HF_TOKEN", "")
        logger.info(f"[HF] BASE URL: {HF_BASE_URL} | MODEL: {HF_MODEL} | TOKEN: {'YES' if api_key else 'MISSING'}")
        return AsyncOpenAI(
            base_url=HF_BASE_URL,
            api_key=api_key,
            http_client=http_client,
        )

    async def _call_with_retry(self, client: AsyncOpenAI, messages: list[dict], max_tokens: int) -> str:
        last_error = None
        for attempt in range(MAX_RETRIES):
            try:
                response = await client.chat.completions.create(
                    model=HF_MODEL,
                    messages=messages,
                    temperature=0.1,
                    max_tokens=max_tokens,
                )
                raw = response.choices[0].message.content or ""
                if not raw.strip():
                    raise ValueError("Empty response from AI model")
                logger.info(f"[HF] Response length: {len(raw)}")
                return raw
            except Exception as e:
                last_error = e
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_BASE_DELAY * (2 ** attempt)
                    logger.warning(f"[HF] Call failed (attempt {attempt + 1}/{MAX_RETRIES}): {e}. Retrying in {delay}s...")
                    await asyncio.sleep(delay)
                else:
                    logger.exception(f"[HF] PIPELINE FAILURE — model={HF_MODEL} error={e}")
        raise last_error or Exception("AI API call failed")

    async def analyze_single(self, review: ReviewInput) -> ReviewAnalysis:
        prompt = REVIEW_ANALYSIS_PROMPT.format(
            product=review.product,
            review=review.review,
            rating=review.rating,
            return_reason=review.return_reason or "N/A",
        )
        async with httpx.AsyncClient() as http_client:
            client = self._get_client(http_client)
            try:
                raw = await self._call_with_retry(
                    client,
                    [
                        {"role": "system", "content": "You are an expert eCommerce review analyst. You extract structured data from product reviews. Always respond with valid JSON only."},
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=250,
                )
                data = _parse_json_response(raw)
                sanitized = _sanitize_analysis(data)
                if sanitized["confidence"] < CONFIDENCE_THRESHOLD:
                    sanitized["analysis_status"] = "fallback"
                return ReviewAnalysis(**sanitized)
            except json.JSONDecodeError:
                return _fallback_analysis()
            except Exception:
                return _failed_analysis()

    async def analyze_batch(self, reviews: list[ReviewInput]) -> list[ReviewAnalysis]:
        reviews_text = "\n".join(
            [
                f"[{i + 1}] Product: {r.product} | Review: {r.review} | "
                f"Rating: {r.rating} | Return Reason: {r.return_reason or 'N/A'}"
                for i, r in enumerate(reviews)
            ]
        )
        prompt = BATCH_ANALYSIS_PROMPT.format(
            reviews_text=reviews_text,
            count=len(reviews),
        )
        async with httpx.AsyncClient() as http_client:
            client = self._get_client(http_client)
            raw = await self._call_with_retry(
                client,
                [
                    {"role": "system", "content": "You are an expert eCommerce review analyst. You extract structured data from product reviews. Always respond with valid JSON arrays only."},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=250 * len(reviews),
            )
            data = _parse_json_response(raw)
            if isinstance(data, list):
                results = []
                for item in data:
                    sanitized = _sanitize_analysis(item)
                    if sanitized["confidence"] < CONFIDENCE_THRESHOLD:
                        sanitized["analysis_status"] = "fallback"
                    results.append(ReviewAnalysis(**sanitized))
            else:
                sanitized = _sanitize_analysis(data)
                results = [ReviewAnalysis(**sanitized)]

            while len(results) < len(reviews):
                results.append(_fallback_analysis())
            return results[: len(reviews)]
