from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class CategoryEnum(str, Enum):
    sizing = "sizing"
    quality = "quality"
    delivery = "delivery"
    packaging = "packaging"
    color_mismatch = "color_mismatch"
    damaged_item = "damaged_item"
    positive = "positive"
    neutral = "neutral"
    unknown = "unknown"


class SeverityEnum(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"


class SentimentEnum(str, Enum):
    positive = "positive"
    neutral = "neutral"
    negative = "negative"


class AnalysisStatusEnum(str, Enum):
    success = "success"
    fallback = "fallback"
    failed = "failed"


class ReviewInput(BaseModel):
    product: str
    review: str
    rating: int = Field(ge=1, le=5)
    return_reason: str | None = None
    # Optional financial & temporal fields
    refund_amount: float | None = None
    order_value: float | None = None
    currency: str | None = None
    review_date: datetime | None = None


class ReviewAnalysis(BaseModel):
    category: CategoryEnum
    issue: str
    severity: SeverityEnum
    sentiment: SentimentEnum
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    analysis_status: AnalysisStatusEnum = AnalysisStatusEnum.success


class InsightResponse(BaseModel):
    title: str
    description: str
    severity: SeverityEnum


class RecommendationResponse(BaseModel):
    title: str
    description: str
    priority: SeverityEnum


class SKUIntelligence(BaseModel):
    product: str
    total_reviews: int
    negative_reviews: int
    return_rate: float
    top_category: str
    top_issue: str
    severity_breakdown: dict[str, int]
    estimated_loss: float
    actual_refund_total: float | None = None


class RevenueImpact(BaseModel):
    total_estimated_leakage: float
    avg_order_value: float
    refund_rate: float
    category_losses: dict[str, float]
    high_risk_skus: list[dict]
    # Real financial data when available
    total_actual_refunds: float | None = None
    total_actual_order_value: float | None = None
    is_estimated: bool = True


class TrendData(BaseModel):
    category_trends: dict[str, list[int]]
    sentiment_over_time: list[dict]
    issue_velocity: list[dict]
    is_time_based: bool = False


class ExecutiveSummary(BaseModel):
    summary: str
    top_risks: list[str]
    key_metrics: dict[str, str]


class DataAvailability(BaseModel):
    """Communicates which optional data columns were present in the upload."""
    has_refund_amount: bool = False
    has_order_value: bool = False
    has_currency: bool = False
    has_date: bool = False
    has_return_reason: bool = False
    detected_currency: str | None = None
    warnings: list[str] = Field(default_factory=list)


class DashboardResponse(BaseModel):
    total_reviews: int
    negative_percentage: float
    top_complaint_category: str
    estimated_refund_impact: float
    category_breakdown: dict[str, int]
    sentiment_distribution: dict[str, int]
    problematic_skus: list[dict]
    return_reason_frequency: dict[str, int]
    analyzed_reviews: list[ReviewAnalysis]
    insights: list[InsightResponse]
    recommendations: list[RecommendationResponse]
    # Operational intelligence fields
    sku_intelligence: list[SKUIntelligence] = []
    revenue_impact: RevenueImpact | None = None
    trend_data: TrendData | None = None
    executive_summary: ExecutiveSummary | None = None
    analysis_quality: dict = Field(default_factory=lambda: {
        "total_analyzed": 0,
        "successful": 0,
        "fallback": 0,
        "failed": 0,
        "success_rate": 0.0,
    })
    # Intelligence layers
    issue_clusters: list[dict] = Field(default_factory=list)
    root_cause_analysis: dict = Field(default_factory=dict)
    ingestion_stats: dict = Field(default_factory=dict)
    data_availability: DataAvailability = Field(default_factory=DataAvailability)
