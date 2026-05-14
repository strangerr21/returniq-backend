import logging
from collections import Counter
from datetime import datetime

from app.schemas.schemas import (
    AnalysisStatusEnum,
    DataAvailability,
    ReviewAnalysis,
    ReviewInput,
    SKUIntelligence,
    RevenueImpact,
    TrendData,
)

logger = logging.getLogger(__name__)

DEFAULT_AVG_ORDER_VALUE = 45.0


def _filter_successful(analyses: list[ReviewAnalysis]) -> list[ReviewAnalysis]:
    """Filter to only successful analyses — fallback/failed never contaminate aggregations."""
    return [a for a in analyses if a.analysis_status == AnalysisStatusEnum.success]


def aggregate_by_category(analyses: list[ReviewAnalysis]) -> dict[str, int]:
    successful = _filter_successful(analyses)
    return dict(Counter(a.category.value for a in successful))


def aggregate_by_severity(analyses: list[ReviewAnalysis]) -> dict[str, int]:
    successful = _filter_successful(analyses)
    return dict(Counter(a.severity.value for a in successful))


def aggregate_by_sentiment(analyses: list[ReviewAnalysis]) -> dict[str, int]:
    successful = _filter_successful(analyses)
    return dict(Counter(a.sentiment.value for a in successful))


def get_top_issues(analyses: list[ReviewAnalysis], n: int = 5) -> list[dict]:
    successful = _filter_successful(analyses)
    issue_counts = Counter(a.issue for a in successful)
    return [
        {"issue": issue, "count": count}
        for issue, count in issue_counts.most_common(n)
    ]


def compute_analysis_quality(analyses: list[ReviewAnalysis]) -> dict:
    """Compute analysis quality metrics."""
    total = len(analyses)
    success = sum(1 for a in analyses if a.analysis_status == AnalysisStatusEnum.success)
    fallback = sum(1 for a in analyses if a.analysis_status == AnalysisStatusEnum.fallback)
    failed = sum(1 for a in analyses if a.analysis_status == AnalysisStatusEnum.failed)

    return {
        "total_analyzed": total,
        "successful": success,
        "fallback": fallback,
        "failed": failed,
        "success_rate": round(success / total * 100, 1) if total > 0 else 0.0,
    }


def compute_sku_intelligence(
    reviews: list[ReviewInput],
    analyses: list[ReviewAnalysis],
    data_availability: DataAvailability | None = None,
) -> list[SKUIntelligence]:
    """Compute SKU-level intelligence with real financial data when available."""
    successful = _filter_successful(analyses)
    has_refunds = data_availability.has_refund_amount if data_availability else False

    # Group by product
    sku_data: dict[str, dict] = {}

    for review, analysis in zip(reviews, analyses):
        if analysis.analysis_status != AnalysisStatusEnum.success:
            continue

        product = review.product
        if product not in sku_data:
            sku_data[product] = {
                "total_reviews": 0,
                "negative_reviews": 0,
                "categories": [],
                "issues": [],
                "severities": [],
                "return_reasons": [],
                "refund_total": 0.0,
                "order_total": 0.0,
            }

        sku_data[product]["total_reviews"] += 1
        if analysis.sentiment.value == "negative":
            sku_data[product]["negative_reviews"] += 1
        sku_data[product]["categories"].append(analysis.category.value)
        sku_data[product]["issues"].append(analysis.issue)
        sku_data[product]["severities"].append(analysis.severity.value)
        if review.return_reason:
            sku_data[product]["return_reasons"].append(review.return_reason)
        if review.refund_amount is not None:
            sku_data[product]["refund_total"] += review.refund_amount
        if review.order_value is not None:
            sku_data[product]["order_total"] += review.order_value

    results: list[SKUIntelligence] = []
    for product, data in sku_data.items():
        total = data["total_reviews"]
        negative = data["negative_reviews"]
        return_rate = round(negative / total * 100, 1) if total > 0 else 0.0

        cat_counter = Counter(data["categories"])
        top_cat = cat_counter.most_common(1)[0][0] if cat_counter else "unknown"

        issue_counter = Counter(data["issues"])
        top_issue = issue_counter.most_common(1)[0][0] if issue_counter else "N/A"

        severity_breakdown = dict(Counter(data["severities"]))

        # Use real refund data if available, otherwise estimate
        actual_refund = data["refund_total"] if has_refunds and data["refund_total"] > 0 else None
        estimated_loss = actual_refund if actual_refund is not None else round(negative * DEFAULT_AVG_ORDER_VALUE, 2)

        results.append(SKUIntelligence(
            product=product,
            total_reviews=total,
            negative_reviews=negative,
            return_rate=return_rate,
            top_category=top_cat,
            top_issue=top_issue,
            severity_breakdown=severity_breakdown,
            estimated_loss=estimated_loss,
            actual_refund_total=actual_refund,
        ))

    # Sort by estimated loss descending
    results.sort(key=lambda x: x.estimated_loss, reverse=True)
    return results


def compute_revenue_impact(
    reviews: list[ReviewInput],
    analyses: list[ReviewAnalysis],
    data_availability: DataAvailability | None = None,
    avg_order_value: float = DEFAULT_AVG_ORDER_VALUE,
) -> RevenueImpact:
    """Compute revenue impact using real financial data when available."""
    successful = _filter_successful(analyses)
    total = len(successful)
    has_refunds = data_availability.has_refund_amount if data_availability else False
    has_order_val = data_availability.has_order_value if data_availability else False

    negative_count = sum(1 for a in successful if a.sentiment.value == "negative")

    # Real financial aggregation
    total_actual_refunds: float | None = None
    total_actual_order_value: float | None = None

    if has_refunds:
        refund_sum = sum(r.refund_amount for r in reviews if r.refund_amount is not None)
        if refund_sum > 0:
            total_actual_refunds = round(refund_sum, 2)

    if has_order_val:
        order_sum = sum(r.order_value for r in reviews if r.order_value is not None)
        if order_sum > 0:
            total_actual_order_value = round(order_sum, 2)
            # Use real avg order value instead of default
            order_count = sum(1 for r in reviews if r.order_value is not None and r.order_value > 0)
            if order_count > 0:
                avg_order_value = round(order_sum / order_count, 2)

    # Primary leakage: use actual refunds if available, else estimate
    is_estimated = total_actual_refunds is None
    if total_actual_refunds is not None:
        total_leakage = total_actual_refunds
    else:
        total_leakage = round(negative_count * avg_order_value, 2)

    refund_rate = round(negative_count / total * 100, 1) if total > 0 else 0.0

    # Category-level losses
    category_negatives: dict[str, list[float]] = {}
    for review, analysis in zip(reviews, analyses):
        if analysis.analysis_status != AnalysisStatusEnum.success:
            continue
        if analysis.sentiment.value == "negative":
            cat = analysis.category.value
            if cat not in category_negatives:
                category_negatives[cat] = []
            refund = review.refund_amount if review.refund_amount is not None else avg_order_value
            category_negatives[cat].append(refund)

    category_losses = {
        cat: round(sum(amounts), 2)
        for cat, amounts in category_negatives.items()
    }

    # High-risk SKUs
    sku_data: dict[str, dict] = {}
    for review, analysis in zip(reviews, analyses):
        if analysis.analysis_status == AnalysisStatusEnum.success and analysis.sentiment.value == "negative":
            product = review.product
            if product not in sku_data:
                sku_data[product] = {"count": 0, "refund_total": 0.0}
            sku_data[product]["count"] += 1
            sku_data[product]["refund_total"] += (
                review.refund_amount if review.refund_amount is not None else avg_order_value
            )

    high_risk_skus = sorted(
        [
            {
                "product": product,
                "negative_reviews": d["count"],
                "estimated_loss": round(d["refund_total"], 2),
                "risk_score": round(d["count"] / total * 100, 1) if total > 0 else 0,
            }
            for product, d in sku_data.items()
        ],
        key=lambda x: x["estimated_loss"],
        reverse=True,
    )[:10]

    return RevenueImpact(
        total_estimated_leakage=total_leakage,
        avg_order_value=avg_order_value,
        refund_rate=refund_rate,
        category_losses=category_losses,
        high_risk_skus=high_risk_skus,
        total_actual_refunds=total_actual_refunds,
        total_actual_order_value=total_actual_order_value,
        is_estimated=is_estimated,
    )


def compute_trend_data(
    analyses: list[ReviewAnalysis],
    reviews: list[ReviewInput] | None = None,
) -> TrendData:
    """Compute trend data — real time-series if dates available, else simulated segments."""
    successful = _filter_successful(analyses)
    total = len(successful)

    if total < 4:
        return TrendData(
            category_trends={},
            sentiment_over_time=[],
            issue_velocity=[],
            is_time_based=False,
        )

    # Check if we have real date data
    has_dates = False
    if reviews:
        dated_reviews = [(r, a) for r, a in zip(reviews, analyses)
                         if a.analysis_status == AnalysisStatusEnum.success and r.review_date is not None]
        has_dates = len(dated_reviews) >= total * 0.5  # at least 50% have dates

    if has_dates and reviews:
        return _compute_time_based_trends(reviews, analyses)
    else:
        return _compute_segment_trends(successful)


def _compute_time_based_trends(
    reviews: list[ReviewInput],
    analyses: list[ReviewAnalysis],
) -> TrendData:
    """Compute real time-series trends from review dates."""
    # Pair and sort by date
    dated = [
        (r, a) for r, a in zip(reviews, analyses)
        if a.analysis_status == AnalysisStatusEnum.success and r.review_date is not None
    ]
    dated.sort(key=lambda x: x[0].review_date)

    if len(dated) < 4:
        return TrendData(category_trends={}, sentiment_over_time=[], issue_velocity=[], is_time_based=True)

    # Group by month (or week if all within same month)
    first_date = dated[0][0].review_date
    last_date = dated[-1][0].review_date
    span_days = (last_date - first_date).days

    if span_days > 60:
        # Monthly buckets
        def bucket_key(dt: datetime) -> str:
            return dt.strftime("%Y-%m")
    elif span_days > 14:
        # Weekly buckets
        def bucket_key(dt: datetime) -> str:
            # ISO week
            return f"W{dt.isocalendar()[1]:02d}"
    else:
        # Daily buckets
        def bucket_key(dt: datetime) -> str:
            return dt.strftime("%m-%d")

    buckets: dict[str, list[tuple]] = {}
    for r, a in dated:
        key = bucket_key(r.review_date)
        if key not in buckets:
            buckets[key] = []
        buckets[key].append((r, a))

    sorted_keys = sorted(buckets.keys())
    # Limit to last 12 periods
    sorted_keys = sorted_keys[-12:]

    # Category trends
    all_categories = set(a.category.value for _, a in dated)
    category_trends: dict[str, list[int]] = {cat: [] for cat in all_categories}
    for key in sorted_keys:
        seg = buckets[key]
        seg_counts = Counter(a.category.value for _, a in seg)
        for cat in all_categories:
            category_trends[cat].append(seg_counts.get(cat, 0))

    # Sentiment over time
    sentiment_over_time = []
    for key in sorted_keys:
        seg = buckets[key]
        seg_sentiments = Counter(a.sentiment.value for _, a in seg)
        sentiment_over_time.append({
            "segment": key,
            "positive": seg_sentiments.get("positive", 0),
            "neutral": seg_sentiments.get("neutral", 0),
            "negative": seg_sentiments.get("negative", 0),
        })

    # Issue velocity
    all_issues = Counter(a.issue for _, a in dated)
    top_issues = all_issues.most_common(5)
    issue_velocity = []
    for issue, total_count in top_issues:
        velocity = []
        for key in sorted_keys:
            seg = buckets[key]
            velocity.append(sum(1 for _, a in seg if a.issue == issue))
        issue_velocity.append({
            "issue": issue,
            "total": total_count,
            "trend": velocity,
        })

    return TrendData(
        category_trends=category_trends,
        sentiment_over_time=sentiment_over_time,
        issue_velocity=issue_velocity,
        is_time_based=True,
    )


def _compute_segment_trends(successful: list[ReviewAnalysis]) -> TrendData:
    """Compute simulated trend segments from batch ordering (legacy fallback)."""
    total = len(successful)
    segment_size = max(1, total // 4)
    segments = [
        successful[i:i + segment_size]
        for i in range(0, total, segment_size)
    ][:4]

    all_categories = set(a.category.value for a in successful)
    category_trends: dict[str, list[int]] = {cat: [] for cat in all_categories}
    for segment in segments:
        seg_counts = Counter(a.category.value for a in segment)
        for cat in all_categories:
            category_trends[cat].append(seg_counts.get(cat, 0))

    sentiment_over_time = []
    for i, segment in enumerate(segments):
        seg_sentiments = Counter(a.sentiment.value for a in segment)
        sentiment_over_time.append({
            "segment": f"Q{i + 1}",
            "positive": seg_sentiments.get("positive", 0),
            "neutral": seg_sentiments.get("neutral", 0),
            "negative": seg_sentiments.get("negative", 0),
        })

    top_issues = Counter(a.issue for a in successful).most_common(5)
    issue_velocity = []
    for issue, total_count in top_issues:
        velocity = []
        for segment in segments:
            velocity.append(sum(1 for a in segment if a.issue == issue))
        issue_velocity.append({
            "issue": issue,
            "total": total_count,
            "trend": velocity,
        })

    return TrendData(
        category_trends=category_trends,
        sentiment_over_time=sentiment_over_time,
        issue_velocity=issue_velocity,
        is_time_based=False,
    )
