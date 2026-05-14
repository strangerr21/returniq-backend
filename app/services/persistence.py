"""Persistence service — writes upload data to the database.

This module is the single integration point for database writes.
All service modules (csv_parser, ai_analyzer, insights_engine) remain
pure functional — persistence is a side effect handled at the orchestration layer.
"""

import logging
import traceback
import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from app.models.models import (
    Upload,
    Review,
    AnalyzedReview,
    DashboardSnapshot,
    IssueCluster,
)
from app.schemas.schemas import (
    DashboardResponse,
    ReviewAnalysis,
    ReviewInput,
)

logger = logging.getLogger(__name__)


async def persist_upload(
    db: AsyncSession,
    filename: str,
    file_type: str,
    reviews: list[ReviewInput],
    analyses: list[ReviewAnalysis],
    dashboard: DashboardResponse,
    ingestion_stats: dict | None = None,
    processing_time_ms: int = 0,
) -> uuid.UUID:
    """Persist an entire upload: metadata, reviews, analyses, and dashboard snapshot.

    Returns the upload UUID for the frontend to reference.
    Raises on any failure so the caller can log the full traceback.
    """
    logger.info(f"PERSIST START — filename='{filename}' reviews={len(reviews)} analyses={len(analyses)}")
    stats = ingestion_stats or {}

    # Count statuses
    success_count = sum(1 for a in analyses if a.analysis_status.value == "success")
    fallback_count = sum(1 for a in analyses if a.analysis_status.value == "fallback")
    failed_count = sum(1 for a in analyses if a.analysis_status.value == "failed")
    total = len(analyses)

    try:
        # ── 1. Insert Upload row ─────────────────────────────────────────────
        logger.info("PERSIST STEP 1: inserting Upload row…")
        upload = Upload(
            filename=filename,
            file_type=file_type,
            total_raw_rows=stats.get("rows_uploaded", len(reviews)),
            valid_rows=stats.get("rows_valid", len(reviews)),
            skipped_rows=stats.get("rows_skipped", 0),
            duplicate_rows=0,  # deduplication removed — complaint frequency preserved
            review_count=len(reviews),
            success_count=success_count,
            fallback_count=fallback_count,
            failed_count=failed_count,
            success_rate=round(success_count / total * 100, 1) if total > 0 else 0.0,
            processing_time_ms=processing_time_ms,
        )
        db.add(upload)
        logger.info("PERSIST STEP 1: Upload added to session — flushing…")
        await db.flush()
        upload_id = upload.id
        logger.info(f"PERSIST STEP 1: Upload flush OK — id={upload_id}")

        # ── 2. Insert Reviews + AnalyzedReviews ─────────────────────────────
        logger.info(f"PERSIST STEP 2: inserting {len(reviews)} reviews + analyzed_reviews…")
        for idx, (review_input, analysis) in enumerate(zip(reviews, analyses)):
            review = Review(
                upload_id=upload_id,
                product=review_input.product,
                review=review_input.review,
                rating=review_input.rating,
                return_reason=review_input.return_reason,
                refund_amount=review_input.refund_amount,
                order_value=review_input.order_value,
                currency=review_input.currency,
                review_date=review_input.review_date,
            )
            db.add(review)
            await db.flush()  # get review.id

            analyzed = AnalyzedReview(
                review_id=review.id,
                category=analysis.category.value,
                issue=analysis.issue,
                severity=analysis.severity.value,
                sentiment=analysis.sentiment.value,
                confidence=analysis.confidence,
                analysis_status=analysis.analysis_status.value,
            )
            db.add(analyzed)

            if (idx + 1) % 50 == 0:
                logger.info(f"PERSIST STEP 2: {idx + 1}/{len(reviews)} reviews flushed")

        logger.info(f"PERSIST STEP 2: all {len(reviews)} review pairs added to session")

        # ── 3. Insert DashboardSnapshot ──────────────────────────────────────
        logger.info("PERSIST STEP 3: inserting DashboardSnapshot…")
        snapshot = DashboardSnapshot(
            upload_id=upload_id,
            total_reviews=dashboard.total_reviews,
            negative_percentage=dashboard.negative_percentage,
            top_complaint_category=dashboard.top_complaint_category,
            estimated_refund_impact=dashboard.estimated_refund_impact,
            category_breakdown=dashboard.category_breakdown,
            sentiment_distribution=dashboard.sentiment_distribution,
            problematic_skus=dashboard.problematic_skus,
            return_reason_frequency=dashboard.return_reason_frequency,
            sku_intelligence=[s.model_dump() for s in dashboard.sku_intelligence],
            revenue_impact=dashboard.revenue_impact.model_dump() if dashboard.revenue_impact else None,
            trend_data=dashboard.trend_data.model_dump() if dashboard.trend_data else None,
            executive_summary=dashboard.executive_summary.model_dump() if dashboard.executive_summary else None,
            analysis_quality=dashboard.analysis_quality,
            insights=[i.model_dump() for i in dashboard.insights],
            recommendations=[r.model_dump() for r in dashboard.recommendations],
            data_availability=dashboard.data_availability.model_dump() if dashboard.data_availability else None,
        )
        db.add(snapshot)
        logger.info("PERSIST STEP 3: DashboardSnapshot added to session")

        # ── 4. Commit everything ─────────────────────────────────────────────
        logger.info("PERSIST STEP 4: committing transaction…")
        await db.commit()
        logger.info(
            f"PERSIST STEP 4: COMMIT SUCCESS — upload_id={upload_id} "
            f"reviews={len(reviews)} success={success_count} "
            f"fallback={fallback_count} failed={failed_count}"
        )

    except Exception:
        logger.error("PERSIST FAILURE — rolling back transaction")
        logger.error(traceback.format_exc())
        await db.rollback()
        raise  # re-raise so routes.py caller can log it too

    return upload_id


async def persist_clusters(
    db: AsyncSession,
    upload_id: uuid.UUID,
    clusters: list[dict],
) -> None:
    """Persist issue clusters for an upload."""
    logger.info(f"PERSIST CLUSTERS START — upload_id={upload_id} count={len(clusters)}")
    try:
        for cluster in clusters:
            db.add(IssueCluster(
                upload_id=upload_id,
                label=cluster["label"],
                category=cluster.get("category"),
                member_count=cluster.get("member_count", 0),
                representative_issue=cluster.get("representative_issue", ""),
                member_issues=cluster.get("member_issues", []),
                severity_score=cluster.get("severity_score", 0.0),
            ))
        logger.info("PERSIST CLUSTERS: committing…")
        await db.commit()
        logger.info(f"PERSIST CLUSTERS: COMMIT SUCCESS — {len(clusters)} clusters for upload {upload_id}")
    except Exception:
        logger.error("PERSIST CLUSTERS FAILURE — rolling back")
        logger.error(traceback.format_exc())
        await db.rollback()
        raise


async def get_upload_history(
    db: AsyncSession,
    limit: int = 20,
    offset: int = 0,
) -> list[dict]:
    """Get list of past uploads with metadata."""
    result = await db.execute(
        select(Upload)
        .order_by(desc(Upload.uploaded_at))
        .offset(offset)
        .limit(limit)
    )
    uploads = result.scalars().all()

    return [
        {
            "id": str(u.id),
            "filename": u.filename,
            "file_type": u.file_type,
            "review_count": u.review_count,
            "success_rate": u.success_rate,
            "success_count": u.success_count,
            "fallback_count": u.fallback_count,
            "failed_count": u.failed_count,
            "uploaded_at": u.uploaded_at.isoformat() if u.uploaded_at else None,
            "processing_time_ms": u.processing_time_ms,
        }
        for u in uploads
    ]


async def get_upload_dashboard(
    db: AsyncSession,
    upload_id: uuid.UUID,
) -> dict | None:
    """Retrieve the full dashboard snapshot for a specific upload."""
    result = await db.execute(
        select(DashboardSnapshot).where(DashboardSnapshot.upload_id == upload_id)
    )
    snapshot = result.scalar_one_or_none()
    if not snapshot:
        return None

    # Also get upload metadata
    upload_result = await db.execute(
        select(Upload).where(Upload.id == upload_id)
    )
    upload = upload_result.scalar_one_or_none()

    return {
        "upload_id": str(upload_id),
        "filename": upload.filename if upload else None,
        "uploaded_at": upload.uploaded_at.isoformat() if upload and upload.uploaded_at else None,
        "total_reviews": snapshot.total_reviews,
        "negative_percentage": snapshot.negative_percentage,
        "top_complaint_category": snapshot.top_complaint_category,
        "estimated_refund_impact": snapshot.estimated_refund_impact,
        "category_breakdown": snapshot.category_breakdown,
        "sentiment_distribution": snapshot.sentiment_distribution,
        "problematic_skus": snapshot.problematic_skus,
        "return_reason_frequency": snapshot.return_reason_frequency,
        "analyzed_reviews": [],  # omit for list view; available via full endpoint
        "insights": snapshot.insights,
        "recommendations": snapshot.recommendations,
        "sku_intelligence": snapshot.sku_intelligence,
        "revenue_impact": snapshot.revenue_impact,
        "trend_data": snapshot.trend_data,
        "executive_summary": snapshot.executive_summary,
        "analysis_quality": snapshot.analysis_quality,
        "data_availability": snapshot.data_availability,
    }


async def get_historical_trends(
    db: AsyncSession,
    limit: int = 10,
) -> dict:
    """Compute real historical trends from persisted uploads."""
    result = await db.execute(
        select(Upload, DashboardSnapshot)
        .join(DashboardSnapshot, Upload.id == DashboardSnapshot.upload_id)
        .order_by(desc(Upload.uploaded_at))
        .limit(limit)
    )
    rows = result.all()

    if not rows:
        return {"uploads": [], "trends": {}}

    timeline = []
    for upload, snapshot in rows:
        timeline.append({
            "upload_id": str(upload.id),
            "filename": upload.filename,
            "date": upload.uploaded_at.isoformat() if upload.uploaded_at else None,
            "total_reviews": snapshot.total_reviews,
            "negative_percentage": snapshot.negative_percentage,
            "estimated_refund_impact": snapshot.estimated_refund_impact,
            "top_complaint_category": snapshot.top_complaint_category,
            "success_rate": upload.success_rate,
            "category_breakdown": snapshot.category_breakdown,
            "sentiment_distribution": snapshot.sentiment_distribution,
        })

    timeline.reverse()  # chronological order

    # Compute deltas if >= 2 uploads
    trends = {}
    if len(timeline) >= 2:
        latest = timeline[-1]
        previous = timeline[-2]
        trends["negative_pct_delta"] = round(
            latest["negative_percentage"] - previous["negative_percentage"], 1
        )
        trends["refund_impact_delta"] = round(
            latest["estimated_refund_impact"] - previous["estimated_refund_impact"], 2
        )
        trends["review_count_delta"] = latest["total_reviews"] - previous["total_reviews"]

        # Category changes
        prev_cats = previous.get("category_breakdown", {})
        curr_cats = latest.get("category_breakdown", {})
        cat_deltas = {}
        all_cats = set(list(prev_cats.keys()) + list(curr_cats.keys()))
        for cat in all_cats:
            cat_deltas[cat] = curr_cats.get(cat, 0) - prev_cats.get(cat, 0)
        trends["category_deltas"] = cat_deltas

    return {
        "uploads": timeline,
        "trends": trends,
    }
