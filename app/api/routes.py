import logging
import time
import traceback
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.database import get_db
from app.services.ai_analyzer import analyze_reviews
from app.services.csv_parser import parse_csv_bytes, parse_excel_bytes
from app.services.insights_engine import generate_insights
from app.services.clustering import cluster_issues
from app.services.root_cause import analyze_root_causes
from app.services.providers import get_available_models
from app.services.persistence import (
    get_historical_trends,
    get_upload_dashboard,
    get_upload_history,
    persist_clusters,
    persist_upload,
)
from app.schemas.schemas import DashboardResponse
from app.models.models import Upload, Review, AnalyzedReview

logger = logging.getLogger(__name__)

router = APIRouter()

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
MAX_REVIEWS = 1000


@router.post("/analyze", response_model=DashboardResponse)
async def analyze_csv(
    file: UploadFile = File(...),
    provider: str | None = Form(default=None),
    model: str | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Upload a CSV or Excel file of product reviews and get AI-powered analysis."""
    start_time = time.time()

    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    filename = file.filename.lower()
    ext = ""
    for allowed in ALLOWED_EXTENSIONS:
        if filename.endswith(allowed):
            ext = allowed
            break

    if not ext:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type. Accepted formats: {', '.join(ALLOWED_EXTENSIONS)}",
        )

    try:
        content = await file.read()
        if not content or len(content) == 0:
            raise HTTPException(
                status_code=422,
                detail="The uploaded file is empty. Please upload a CSV or Excel file with review data.",
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to read uploaded file: {e}")
        raise HTTPException(status_code=400, detail="Failed to read uploaded file. Please try again.")

    try:
        if ext == ".csv":
            reviews, ingestion_stats, data_availability = parse_csv_bytes(content)
        else:
            reviews, ingestion_stats, data_availability = parse_excel_bytes(content, file.filename)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    if len(reviews) > MAX_REVIEWS:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {MAX_REVIEWS} reviews per upload. Your file contains {len(reviews)} reviews. Please split your file.",
        )

    logger.info(f"Processing {len(reviews)} reviews from '{file.filename}' [provider={provider or 'default'}, model={model or 'default'}]")
    analyses = await analyze_reviews(reviews, provider=provider, model=model)
    dashboard = generate_insights(reviews, analyses, data_availability)

    # ── Semantic clustering + root cause analysis ────────────────────────
    clusters = cluster_issues(analyses)
    root_causes = analyze_root_causes(reviews, analyses, clusters)
    dashboard.issue_clusters = clusters
    dashboard.root_cause_analysis = root_causes
    dashboard.ingestion_stats = ingestion_stats

    # ── Persist to database ──────────────────────────────────────────────
    processing_time_ms = int((time.time() - start_time) * 1000)
    upload_id: uuid.UUID | None = None
    try:
        upload_id = await persist_upload(
            db=db,
            filename=file.filename or "unknown",
            file_type=ext.lstrip("."),
            reviews=reviews,
            analyses=analyses,
            dashboard=dashboard,
            ingestion_stats=ingestion_stats,
            processing_time_ms=processing_time_ms,
        )
        logger.info(f"ROUTE: persist_upload completed — upload_id={upload_id}")

        # Persist clusters (separate commit, non-fatal)
        if clusters:
            try:
                await persist_clusters(db, upload_id, clusters)
            except Exception:
                logger.error("ROUTE: persist_clusters FAILED (non-fatal):")
                logger.error(traceback.format_exc())

    except Exception:
        logger.error("ROUTE: persist_upload FAILED — full traceback below:")
        logger.error(traceback.format_exc())
        # Non-fatal: dashboard response is still returned to the client,
        # but the error is now fully visible in logs.
    # ─────────────────────────────────────────────────────────────────────

    logger.info(
        f"ROUTE: returning dashboard — upload_id={upload_id} "
        f"reviews={len(reviews)} time={processing_time_ms}ms"
    )
    return dashboard


@router.get("/models")
async def list_models():
    """Return list of available AI models/providers based on current configuration."""
    models = get_available_models()
    return {"models": models}


@router.get("/uploads")
async def list_uploads(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """List past upload history with metadata."""
    uploads = await get_upload_history(db, limit=limit, offset=offset)
    return {"uploads": uploads, "total": len(uploads)}


@router.get("/uploads/{upload_id}")
async def get_upload(
    upload_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """Retrieve the full dashboard snapshot for a specific upload."""
    result = await get_upload_dashboard(db, upload_id)
    if not result:
        raise HTTPException(status_code=404, detail="Upload not found")
    return result


@router.get("/trends")
async def get_trends(
    limit: int = Query(default=10, ge=2, le=50),
    db: AsyncSession = Depends(get_db),
):
    """Get historical trends across uploads."""
    return await get_historical_trends(db, limit=limit)


@router.get("/debug/db-test")
async def debug_db_test(db: AsyncSession = Depends(get_db)):
    """Temporary diagnostic endpoint.

    Inserts a minimal test Upload + Review + AnalyzedReview, commits, reads back,
    then deletes the test row. Returns a clear success/failure JSON.

    Use this to verify the persistence layer independently of the AI pipeline.
    """
    result: dict = {
        "db_reachable": False,
        "select_1": False,
        "insert_upload": False,
        "insert_review": False,
        "commit": False,
        "read_back": False,
        "cleanup": False,
        "error": None,
    }

    try:
        # 1. Verify connection
        row = await db.execute(text("SELECT 1"))
        row.fetchone()
        result["db_reachable"] = True
        result["select_1"] = True
        logger.info("DEBUG DB TEST: SELECT 1 OK")

        # 2. Insert test upload
        test_upload = Upload(
            filename="__debug_test__",
            file_type="csv",
            review_count=1,
            success_count=1,
        )
        db.add(test_upload)
        await db.flush()
        result["insert_upload"] = True
        logger.info(f"DEBUG DB TEST: Upload flush OK — id={test_upload.id}")

        # 3. Insert test review
        test_review = Review(
            upload_id=test_upload.id,
            product="Debug Product",
            review="This is a test review inserted by the debug endpoint.",
            rating=3,
        )
        db.add(test_review)
        await db.flush()
        result["insert_review"] = True
        logger.info(f"DEBUG DB TEST: Review flush OK — id={test_review.id}")

        # 4. Commit
        await db.commit()
        result["commit"] = True
        logger.info("DEBUG DB TEST: COMMIT SUCCESS")

        # 5. Read back to confirm
        check = await db.execute(
            text("SELECT id FROM uploads WHERE filename = '__debug_test__' LIMIT 1")
        )
        found = check.fetchone()
        result["read_back"] = found is not None
        logger.info(f"DEBUG DB TEST: read-back → {'FOUND' if found else 'NOT FOUND'}")

        # 6. Cleanup — delete test rows
        if found:
            await db.execute(
                text("DELETE FROM reviews WHERE upload_id = :uid"),
                {"uid": str(test_upload.id)},
            )
            await db.execute(
                text("DELETE FROM uploads WHERE filename = '__debug_test__'")
            )
            await db.commit()
            result["cleanup"] = True
            logger.info("DEBUG DB TEST: cleanup committed")

    except Exception:
        err = traceback.format_exc()
        result["error"] = err
        logger.error(f"DEBUG DB TEST FAILED:\n{err}")
        await db.rollback()

    return result
