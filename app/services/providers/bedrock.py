"""AWS Bedrock provider — supports Amazon Nova and future Bedrock models."""

import asyncio
import json
import logging
import os
import re

from app.prompts.templates import BATCH_ANALYSIS_PROMPT, REVIEW_ANALYSIS_PROMPT
from app.schemas.schemas import AnalysisStatusEnum, ReviewAnalysis, ReviewInput
from app.services.providers.base import BaseProvider

logger = logging.getLogger(__name__)

BEDROCK_MODEL = "amazon.nova-2-lite-v1:0"
BEDROCK_DISPLAY_NAME = "Amazon Nova 2 Lite"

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


def _get_bedrock_client():
    """Create a boto3 Bedrock Runtime client."""
    import boto3

    region = os.getenv("AWS_REGION", "us-east-1")
    session_token = os.getenv("AWS_SESSION_TOKEN")

    kwargs = {
        "service_name": "bedrock-runtime",
        "region_name": region,
        "aws_access_key_id": os.getenv("AWS_ACCESS_KEY_ID"),
        "aws_secret_access_key": os.getenv("AWS_SECRET_ACCESS_KEY"),
    }
    if session_token:
        kwargs["aws_session_token"] = session_token

    return boto3.client(**kwargs)


class BedrockProvider(BaseProvider):
    """AWS Bedrock provider supporting Amazon Nova and other Bedrock models."""

    provider_id = "bedrock"
    model_id = BEDROCK_MODEL
    display_name = "AWS / Amazon Nova Lite"
    description = "Balanced model with strong reasoning capabilities"

    @classmethod
    def is_available(cls) -> bool:
        access_key = os.getenv("AWS_ACCESS_KEY_ID", "").strip()
        secret_key = os.getenv("AWS_SECRET_ACCESS_KEY", "").strip()
        return bool(access_key and secret_key)

    @classmethod
    def get_model_info(cls) -> dict:
        return {
            "provider": cls.provider_id,
            "model": cls.model_id,
            "display_name": cls.display_name,
            "description": cls.description,
            "available": cls.is_available(),
        }

    async def _invoke_model(self, messages: list[dict], max_tokens: int) -> str:
        """Invoke Bedrock model using the Converse API (async via thread executor)."""
        import asyncio

        client = _get_bedrock_client()

        # Build Bedrock Converse API request
        bedrock_messages = []
        system_prompt = None
        for msg in messages:
            if msg["role"] == "system":
                system_prompt = msg["content"]
            else:
                bedrock_messages.append({
                    "role": msg["role"],
                    "content": [{"text": msg["content"]}],
                })

        kwargs = {
            "modelId": self.model_id,
            "messages": bedrock_messages,
            "inferenceConfig": {
                "maxTokens": max_tokens,
                "temperature": 0.1,
            },
        }
        if system_prompt:
            kwargs["system"] = [{"text": system_prompt}]

        # Run synchronous boto3 call in thread executor to avoid blocking
        loop = asyncio.get_event_loop()
        response = await loop.run_in_executor(None, lambda: client.converse(**kwargs))

        # Extract text from response
        output = response.get("output", {})
        message = output.get("message", {})
        content_blocks = message.get("content", [])

        text_parts = []
        for block in content_blocks:
            if "text" in block:
                text_parts.append(block["text"])

        result = "\n".join(text_parts)
        if not result.strip():
            raise ValueError("Empty response from Bedrock model")
        return result

    async def _call_with_retry(self, messages: list[dict], max_tokens: int) -> str:
        last_error = None
        for attempt in range(MAX_RETRIES):
            try:
                raw = await self._invoke_model(messages, max_tokens)
                logger.info(f"[Bedrock] Response length: {len(raw)}")
                return raw
            except Exception as e:
                last_error = e
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_BASE_DELAY * (2 ** attempt)
                    logger.warning(f"[Bedrock] Call failed (attempt {attempt + 1}/{MAX_RETRIES}): {e}. Retrying in {delay}s...")
                    await asyncio.sleep(delay)
                else:
                    logger.exception(f"[Bedrock] PIPELINE FAILURE — model={self.model_id} error={e}")
        raise last_error or Exception("Bedrock API call failed")

    async def analyze_single(self, review: ReviewInput) -> ReviewAnalysis:
        prompt = REVIEW_ANALYSIS_PROMPT.format(
            product=review.product,
            review=review.review,
            rating=review.rating,
            return_reason=review.return_reason or "N/A",
        )
        try:
            raw = await self._call_with_retry(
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
        try:
            raw = await self._call_with_retry(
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
        except Exception as e:
            logger.warning(f"[Bedrock] Batch failed, falling back to individual: {e}")
            results = []
            for review in reviews:
                result = await self.analyze_single(review)
                results.append(result)
            return results
