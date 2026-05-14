import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship

from app.models.database import Base


def _utcnow():
    return datetime.now(timezone.utc)


def _uuid():
    return uuid.uuid4()


# ── Upload tracking ──────────────────────────────────────────────────────────

class Upload(Base):
    __tablename__ = "uploads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    filename = Column(String(500), nullable=False)
    file_type = Column(String(10), nullable=False)  # csv, xlsx, xls
    total_raw_rows = Column(Integer, default=0)
    valid_rows = Column(Integer, default=0)
    skipped_rows = Column(Integer, default=0)
    duplicate_rows = Column(Integer, default=0)
    review_count = Column(Integer, default=0)
    success_count = Column(Integer, default=0)
    fallback_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    success_rate = Column(Float, default=0.0)
    processing_time_ms = Column(Integer, default=0)
    uploaded_at = Column(DateTime(timezone=True), default=_utcnow)

    reviews = relationship("Review", back_populates="upload", cascade="all, delete-orphan")
    dashboard_snapshot = relationship("DashboardSnapshot", back_populates="upload", uselist=False, cascade="all, delete-orphan")


# ── Reviews ──────────────────────────────────────────────────────────────────

class Review(Base):
    __tablename__ = "reviews"

    id = Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    upload_id = Column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False)
    product = Column(String(255), nullable=False)
    review = Column(Text, nullable=False)
    rating = Column(Integer, nullable=False)
    return_reason = Column(String(255), nullable=True)
    refund_amount = Column(Float, nullable=True)
    order_value = Column(Float, nullable=True)
    currency = Column(String(10), nullable=True)
    review_date = Column(DateTime(timezone=True), nullable=True)  # from CSV if available
    created_at = Column(DateTime(timezone=True), default=_utcnow)

    upload = relationship("Upload", back_populates="reviews")
    analysis = relationship("AnalyzedReview", back_populates="review_rel", uselist=False, cascade="all, delete-orphan")


class AnalyzedReview(Base):
    __tablename__ = "analyzed_reviews"

    id = Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    review_id = Column(UUID(as_uuid=True), ForeignKey("reviews.id"), nullable=False)
    category = Column(String(50), nullable=False)
    issue = Column(String(255), nullable=False)
    severity = Column(String(20), nullable=False)
    sentiment = Column(String(20), nullable=False)
    confidence = Column(Float, default=0.0)
    analysis_status = Column(String(20), default="success")
    created_at = Column(DateTime(timezone=True), default=_utcnow)

    review_rel = relationship("Review", back_populates="analysis")


# ── Dashboard snapshot (full response persisted per upload) ──────────────────

class DashboardSnapshot(Base):
    __tablename__ = "dashboard_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    upload_id = Column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False, unique=True)

    total_reviews = Column(Integer, default=0)
    negative_percentage = Column(Float, default=0.0)
    top_complaint_category = Column(String(100), default="N/A")
    estimated_refund_impact = Column(Float, default=0.0)

    category_breakdown = Column(JSONB, default=dict)
    sentiment_distribution = Column(JSONB, default=dict)
    problematic_skus = Column(JSONB, default=list)
    return_reason_frequency = Column(JSONB, default=dict)
    sku_intelligence = Column(JSONB, default=list)
    revenue_impact = Column(JSONB, nullable=True)
    trend_data = Column(JSONB, nullable=True)
    executive_summary = Column(JSONB, nullable=True)
    analysis_quality = Column(JSONB, default=dict)
    insights = Column(JSONB, default=list)
    recommendations = Column(JSONB, default=list)
    data_availability = Column(JSONB, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    upload = relationship("Upload", back_populates="dashboard_snapshot")


# ── Issue clusters ───────────────────────────────────────────────────────────

class IssueCluster(Base):
    __tablename__ = "issue_clusters"

    id = Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    upload_id = Column(UUID(as_uuid=True), ForeignKey("uploads.id"), nullable=False)
    label = Column(String(255), nullable=False)
    category = Column(String(50), nullable=True)
    member_count = Column(Integer, default=0)
    representative_issue = Column(String(255), nullable=False)
    member_issues = Column(JSONB, default=list)
    severity_score = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
