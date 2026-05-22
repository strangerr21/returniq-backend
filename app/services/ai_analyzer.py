import asyncio
import json
import logging
import os
import re

import httpx
import truststore
from openai import AsyncOpenAI

from app.prompts.templates import BATCH_ANALYSIS_PROMPT, REVIEW_ANALYSIS_PROMPT
from app.schemas.schemas import (
    AnalysisStatusEnum,
    ReviewAnalysis,
    ReviewInput,
)

# Inject Windows/OS system certificates into Python's SSL so corporate proxies
# that perform SSL inspection are trusted automatically.
# Must be called before any HTTPS connections are made.
truststore.inject_into_ssl()

logger = logging.getLogger(__name__)

BATCH_SIZE = 5
MAX_CONCURRENT_BATCHES = 3
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0

# ── Hardcoded provider: HuggingFace Inference Router ─────────────────────────
# There is ONE provider, ONE model, ONE token. No fallbacks, no alternatives.
HF_BASE_URL = "https://router.huggingface.co/v1"
HF_MODEL    = "microsoft/Phi-4-mini-instruct:featherless-ai"
# ─────────────────────────────────────────────────────────────────────────────

VALID_CATEGORIES = {
    "sizing", "quality", "delivery", "packaging", "color_mismatch",
    "damaged_item", "positive", "neutral", "unknown",
}
VALID_SEVERITIES = {"low", "medium", "high"}
VALID_SENTIMENTS = {"positive", "neutral", "negative"}

CONFIDENCE_THRESHOLD = 0.5


def get_client(http_client: httpx.AsyncClient) -> AsyncOpenAI:
    """Build an async HuggingFace Router client that trusts the OS cert store.

    Uses AsyncOpenAI with httpx.AsyncClient so the event loop is never blocked.
    truststore.inject_into_ssl() (called at module load) ensures the client
    trusts corporate proxy CA certs automatically.

    Token source: HF_TOKEN from .env — no other token or provider is used.
    """
    api_key = os.getenv("HF_TOKEN", "")

    logger.info("===== AI CONFIGURATION =====")
    logger.info(f"BASE URL: {HF_BASE_URL}")
    logger.info(f"MODEL: {HF_MODEL}")
    logger.info(f"HF TOKEN LOADED: {bool(api_key)}")
    logger.info(f"HF TOKEN PREFIX: {api_key[:10] if api_key else 'MISSING'}")
    logger.info("================================")

    return AsyncOpenAI(
        base_url=HF_BASE_URL,
        api_key=api_key,
        http_client=http_client,
    )


def _parse_json_response(text: str) -> dict | list:
    """Extract JSON from a possibly wrapped response with sanitization."""
    text = text.strip()

    # Strip markdown code fences
    if text.startswith("```"):
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()

    # Remove trailing commas before closing braces/brackets (common LLM error)
    text = re.sub(r",\s*([}\]])", r"\1", text)

    # Fix unquoted keys
    text = re.sub(r"(\{|,)\s*(\w+)\s*:", r'\1 "\2":', text)

    # Find the first JSON structure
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

    # Extract or estimate confidence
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
    """Generate a clearly-marked fallback analysis that won't contaminate aggregations."""
    return ReviewAnalysis(
        category="unknown",
        issue="analysis unavailable",
        severity="medium",
        sentiment="neutral",
        confidence=0.0,
        analysis_status=AnalysisStatusEnum.fallback,
    )


def _failed_analysis() -> ReviewAnalysis:
    """Generate a failed analysis marker."""
    return ReviewAnalysis(
        category="unknown",
        issue="analysis failed",
        severity="medium",
        sentiment="neutral",
        confidence=0.0,
        analysis_status=AnalysisStatusEnum.failed,
    )


async def _call_with_retry(client: AsyncOpenAI, messages: list[dict], max_tokens: int) -> str:
    """Async HuggingFace Router call with exponential backoff.

    Fully async: never blocks the event loop during HTTP calls or retry delays.
    Always uses HF_MODEL (microsoft/Phi-4-mini-instruct:fastest) — no fallback.
    """
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            logger.info("===== SENDING AI REQUEST =====")
            logger.info(f"MODEL USED: {HF_MODEL}")
            logger.info(f"BASE URL: {HF_BASE_URL}")
            logger.info(f"MESSAGE COUNT: {len(messages)}")
            logger.info(f"MAX TOKENS: {max_tokens}")

            response = await client.chat.completions.create(
                model=HF_MODEL,
                messages=messages,
                temperature=0.1,
                max_tokens=max_tokens,
            )
            raw = response.choices[0].message.content or ""

            logger.info("===== AI RESPONSE RECEIVED =====")
            logger.info(f"MODEL RESPONSE LENGTH: {len(raw)}")
            logger.info(f"RAW RESPONSE: {raw[:500]}")

            if not raw.strip():
                raise ValueError("Empty response from AI model")
            return raw
        except Exception as e:
            last_error = e
            if attempt < MAX_RETRIES - 1:
                delay = RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    f"AI API call failed (attempt {attempt + 1}/{MAX_RETRIES}): "
                    f"{type(e).__name__}: {e}. Retrying in {delay}s..."
                )
                await asyncio.sleep(delay)
            else:
                logger.exception(
                    f"AI PIPELINE FAILURE — model={HF_MODEL} "
                    f"attempt={attempt + 1}/{MAX_RETRIES} error={e}"
                )

    raise last_error or Exception("AI API call failed")


async def analyze_single(client: AsyncOpenAI, review: ReviewInput) -> ReviewAnalysis:
    prompt = REVIEW_ANALYSIS_PROMPT.format(
        product=review.product,
        review=review.review,
        rating=review.rating,
        return_reason=review.return_reason or "N/A",
    )

    try:
        raw = await _call_with_retry(
            client,
            [
                {"role": "system", "content": "You are an expert eCommerce review analyst. You extract structured data from product reviews. Always respond with valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=250,
        )
        data = _parse_json_response(raw)
        logger.info("===== PARSED AI JSON =====")
        logger.info(f"PARSED DATA: {data}")

        sanitized = _sanitize_analysis(data)
        logger.info("===== SANITIZED OUTPUT =====")
        logger.info(f"SANITIZED ANALYSIS: {sanitized}")

        # Apply confidence filtering
        if sanitized["confidence"] < CONFIDENCE_THRESHOLD:
            logger.info(
                f"Low confidence ({sanitized['confidence']}) for review of '{review.product}', "
                f"marking as fallback"
            )
            sanitized["analysis_status"] = "fallback"

        return ReviewAnalysis(**sanitized)
    except json.JSONDecodeError as e:
        logger.exception(f"AI PIPELINE FAILURE — JSON parse error for '{review.product}': {e}")
        return _fallback_analysis()
    except Exception as e:
        logger.exception(f"AI PIPELINE FAILURE — analysis failed for '{review.product}': {e}")
        return _failed_analysis()


async def analyze_batch(
    client: AsyncOpenAI, reviews: list[ReviewInput]
) -> list[ReviewAnalysis]:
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

    raw = await _call_with_retry(
        client,
        [
            {"role": "system", "content": "You are an expert eCommerce review analyst. You extract structured data from product reviews. Always respond with valid JSON arrays only."},
            {"role": "user", "content": prompt},
        ],
        max_tokens=250 * len(reviews),
    )

    data = _parse_json_response(raw)
    logger.info("===== PARSED AI JSON (BATCH) =====")
    logger.info(f"PARSED DATA: {data}")

    if isinstance(data, list):
        results = []
        for item in data:
            sanitized = _sanitize_analysis(item)
            logger.info("===== SANITIZED OUTPUT (BATCH ITEM) =====")
            logger.info(f"SANITIZED ANALYSIS: {sanitized}")
            if sanitized["confidence"] < CONFIDENCE_THRESHOLD:
                sanitized["analysis_status"] = "fallback"
            results.append(ReviewAnalysis(**sanitized))
    else:
        sanitized = _sanitize_analysis(data)
        logger.info("===== SANITIZED OUTPUT (SINGLE FROM BATCH) =====")
        logger.info(f"SANITIZED ANALYSIS: {sanitized}")
        results = [ReviewAnalysis(**sanitized)]

    # Pad if AI returned fewer results than expected
    while len(results) < len(reviews):
        results.append(_fallback_analysis())

    return results[: len(reviews)]


async def analyze_reviews(
    reviews: list[ReviewInput],
    provider: str | None = None,
    model: str | None = None,
) -> list[ReviewAnalysis]:
    """Analyze all reviews with concurrent batching for performance.

    Args:
        reviews: List of reviews to analyze.
        provider: Optional provider ID (e.g. "hf", "bedrock"). Defaults to HuggingFace.
        model: Optional model ID. Defaults to Phi-4 Mini Instruct.

    If provider/model are specified, delegates to the provider registry.
    Otherwise, uses the original HuggingFace path for full backward compatibility.
    """
    # ── Provider-routed path ─────────────────────────────────────────────────
    if provider or model:
        from app.services.providers import get_provider as _get_provider
        ai_provider = _get_provider(provider, model)
        return await _analyze_with_provider(ai_provider, reviews)

    # ── Original HuggingFace path (unchanged, backward compatible) ───────────
    async with httpx.AsyncClient() as http_client:
        client = get_client(http_client)
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_BATCHES)

        async def process_batch(batch: list[ReviewInput]) -> list[ReviewAnalysis]:
            async with semaphore:
                try:
                    return await analyze_batch(client, batch)
                except Exception as e:
                    logger.warning(f"Batch analysis failed, falling back to individual: {e}")
                    results = []
                    for review in batch:
                        try:
                            result = await analyze_single(client, review)
                            results.append(result)
                        except Exception:
                            results.append(_failed_analysis())
                    return results

        # Create all batch tasks
        batches = [reviews[i:i + BATCH_SIZE] for i in range(0, len(reviews), BATCH_SIZE)]
        batch_results = await asyncio.gather(*[process_batch(b) for b in batches])

        # Flatten results and count stats
        results: list[ReviewAnalysis] = []
        success_count = 0
        fallback_count = 0
        failed_count = 0

        for batch_result in batch_results:
            for r in batch_result:
                results.append(r)
                if r.analysis_status == AnalysisStatusEnum.success:
                    success_count += 1
                elif r.analysis_status == AnalysisStatusEnum.fallback:
                    fallback_count += 1
                else:
                    failed_count += 1

    total = len(results)
    logger.info("===== FINAL ANALYSIS STATS =====")
    logger.info(f"SUCCESS: {success_count}")
    logger.info(f"FALLBACK: {fallback_count}")
    logger.info(f"FAILED: {failed_count}")
    logger.info(
        f"Analysis complete: {total} total — "
        f"{round(success_count / total * 100, 1) if total > 0 else 0}% success rate"
    )

    return results


async def _analyze_with_provider(
    provider, reviews: list[ReviewInput]
) -> list[ReviewAnalysis]:
    """Route analysis through a provider instance with batching."""
    from app.services.providers.base import BaseProvider

    BATCH_SIZE_PROVIDER = 5
    MAX_CONCURRENT = 3
    semaphore = asyncio.Semaphore(MAX_CONCURRENT)

    async def process_batch(batch: list[ReviewInput]) -> list[ReviewAnalysis]:
        async with semaphore:
            try:
                return await provider.analyze_batch(batch)
            except Exception as e:
                logger.warning(f"[{provider.provider_id}] Batch failed, falling back to individual: {e}")
                results = []
                for review in batch:
                    try:
                        result = await provider.analyze_single(review)
                        results.append(result)
                    except Exception:
                        results.append(_failed_analysis())
                return results

    batches = [reviews[i:i + BATCH_SIZE_PROVIDER] for i in range(0, len(reviews), BATCH_SIZE_PROVIDER)]
    batch_results = await asyncio.gather(*[process_batch(b) for b in batches])

    results: list[ReviewAnalysis] = []
    success_count = 0
    fallback_count = 0
    failed_count = 0

    for batch_result in batch_results:
        for r in batch_result:
            results.append(r)
            if r.analysis_status == AnalysisStatusEnum.success:
                success_count += 1
            elif r.analysis_status == AnalysisStatusEnum.fallback:
                fallback_count += 1
            else:
                failed_count += 1

    total = len(results)
    logger.info(f"===== [{provider.provider_id}] FINAL ANALYSIS STATS =====")
    logger.info(f"SUCCESS: {success_count}")
    logger.info(f"FALLBACK: {fallback_count}")
    logger.info(f"FAILED: {failed_count}")
    logger.info(
        f"Analysis complete: {total} total — "
        f"{round(success_count / total * 100, 1) if total > 0 else 0}% success rate"
    )

    return results
