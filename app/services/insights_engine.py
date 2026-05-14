import logging
import os
from collections import Counter

from app.analysis.aggregator import (
    _filter_successful,
    compute_analysis_quality,
    compute_revenue_impact,
    compute_sku_intelligence,
    compute_trend_data,
    get_top_issues,
)
from app.schemas.schemas import (
    AnalysisStatusEnum,
    DataAvailability,
    DashboardResponse,
    ExecutiveSummary,
    InsightResponse,
    RecommendationResponse,
    ReviewAnalysis,
    ReviewInput,
    SeverityEnum,
)

logger = logging.getLogger(__name__)

CATEGORY_RECOMMENDATIONS: dict[str, list[RecommendationResponse]] = {
    "sizing": [
        RecommendationResponse(
            title="Add Sizing Guidance",
            description="Recommend customers size up. Add detailed size charts with body measurements.",
            priority=SeverityEnum.high,
        ),
        RecommendationResponse(
            title="Include Fit Reference Photos",
            description="Show the product on diverse body types to set accurate sizing expectations.",
            priority=SeverityEnum.medium,
        ),
    ],
    "quality": [
        RecommendationResponse(
            title="Quality Audit Required",
            description="Conduct a supplier quality audit focusing on the most commonly reported defects.",
            priority=SeverityEnum.high,
        ),
        RecommendationResponse(
            title="Strengthen QC Process",
            description="Implement stricter quality control checkpoints before shipping.",
            priority=SeverityEnum.medium,
        ),
    ],
    "delivery": [
        RecommendationResponse(
            title="Optimize Shipping Process",
            description="Review logistics partners and delivery timelines to reduce delays and misdeliveries.",
            priority=SeverityEnum.high,
        ),
    ],
    "packaging": [
        RecommendationResponse(
            title="Improve Packaging Durability",
            description="Use reinforced packaging materials to prevent product damage during transit.",
            priority=SeverityEnum.high,
        ),
    ],
    "color_mismatch": [
        RecommendationResponse(
            title="Update Product Images",
            description="Reshoot product photos with accurate color calibration to match real appearance.",
            priority=SeverityEnum.high,
        ),
        RecommendationResponse(
            title="Add Color Disclaimers",
            description="Include notes about potential color variation across different screens.",
            priority=SeverityEnum.low,
        ),
    ],
    "damaged_item": [
        RecommendationResponse(
            title="Improve Packaging Protection",
            description="Add protective inserts and fragile labels to reduce damage during transit.",
            priority=SeverityEnum.high,
        ),
        RecommendationResponse(
            title="Switch Shipping Partners",
            description="Evaluate alternative carriers with better handling records for fragile items.",
            priority=SeverityEnum.medium,
        ),
    ],
}


def generate_insights(
    reviews: list[ReviewInput],
    analyses: list[ReviewAnalysis],
    data_availability: DataAvailability | None = None,
) -> DashboardResponse:
    total = len(reviews)
    successful = _filter_successful(analyses)
    successful_total = len(successful)
    avail = data_availability or DataAvailability()

    # Sentiment distribution (only from successful analyses)
    sentiment_counts = Counter(a.sentiment.value for a in successful)
    negative_count = sentiment_counts.get("negative", 0)
    negative_pct = round((negative_count / successful_total) * 100, 1) if successful_total > 0 else 0

    # Category breakdown (only from successful analyses, exclude positive/neutral/unknown)
    category_counts = Counter(a.category.value for a in successful)
    complaint_categories = {
        k: v for k, v in category_counts.items()
        if k not in ("positive", "neutral", "unknown")
    }
    top_category = (
        Counter(complaint_categories).most_common(1)[0][0]
        if complaint_categories
        else "N/A"
    )

    # Refund impact — use real data if available
    avg_order_value = 45.0
    if avail.has_refund_amount:
        real_refund_total = sum(r.refund_amount for r in reviews if r.refund_amount is not None)
        estimated_impact = round(real_refund_total, 2) if real_refund_total > 0 else round(negative_count * avg_order_value, 2)
    elif avail.has_order_value:
        order_vals = [r.order_value for r in reviews if r.order_value is not None and r.order_value > 0]
        if order_vals:
            avg_order_value = round(sum(order_vals) / len(order_vals), 2)
        estimated_impact = round(negative_count * avg_order_value, 2)
    else:
        estimated_impact = round(negative_count * avg_order_value, 2)

    # Problematic SKUs (only successful analyses)
    product_issues: dict[str, int] = {}
    for review, analysis in zip(reviews, analyses):
        if analysis.analysis_status == AnalysisStatusEnum.success and analysis.sentiment.value == "negative":
            product_issues[review.product] = product_issues.get(review.product, 0) + 1

    problematic_skus = sorted(
        [{"product": k, "issues": v} for k, v in product_issues.items()],
        key=lambda x: x["issues"],
        reverse=True,
    )[:10]

    # Return reason frequency
    return_reasons = Counter(r.return_reason for r in reviews if r.return_reason)

    # Generate insights and recommendations
    insights = _generate_insight_texts(successful, category_counts, sentiment_counts, successful_total, avail)
    recommendations = _generate_recommendations(category_counts, reviews, successful)

    # Compute intelligence layers
    analysis_quality = compute_analysis_quality(analyses)
    sku_intelligence = compute_sku_intelligence(reviews, analyses, avail)
    revenue_impact = compute_revenue_impact(reviews, analyses, avail, avg_order_value)
    trend_data = compute_trend_data(analyses, reviews)

    # Generate executive summary
    top_issues = get_top_issues(analyses, n=3)
    executive_summary = _generate_executive_summary(
        total=total,
        negative_pct=negative_pct,
        top_category=top_category,
        category_counts=complaint_categories,
        high_severity_count=sum(1 for a in successful if a.severity.value == "high"),
        estimated_impact=estimated_impact,
        worst_sku=problematic_skus[0]["product"] if problematic_skus else "N/A",
        top_issues=top_issues,
        sku_intelligence=sku_intelligence,
        data_availability=avail,
    )

    return DashboardResponse(
        total_reviews=total,
        negative_percentage=negative_pct,
        top_complaint_category=top_category,
        estimated_refund_impact=estimated_impact,
        category_breakdown=dict(category_counts),
        sentiment_distribution=dict(sentiment_counts),
        problematic_skus=problematic_skus,
        return_reason_frequency=dict(return_reasons),
        analyzed_reviews=list(analyses),
        insights=insights,
        recommendations=recommendations,
        sku_intelligence=sku_intelligence,
        revenue_impact=revenue_impact,
        trend_data=trend_data,
        executive_summary=executive_summary,
        analysis_quality=analysis_quality,
        data_availability=avail,
    )


def _generate_executive_summary(
    total: int,
    negative_pct: float,
    top_category: str,
    category_counts: dict,
    high_severity_count: int,
    estimated_impact: float,
    worst_sku: str,
    top_issues: list[dict],
    sku_intelligence: list,
    data_availability: DataAvailability | None = None,
) -> ExecutiveSummary:
    """Generate an executive summary from analysis data."""
    avail = data_availability or DataAvailability()
    is_financial_real = avail.has_refund_amount

    # Build top risks
    top_risks = []
    if negative_pct > 50:
        top_risks.append(f"Critical: {negative_pct}% negative sentiment indicates systemic product issues")
    elif negative_pct > 30:
        top_risks.append(f"Warning: {negative_pct}% negative sentiment requires attention")

    if top_category != "N/A":
        cat_label = top_category.replace("_", " ").title()
        cat_count = category_counts.get(top_category, 0)
        cat_pct = round(cat_count / sum(category_counts.values()) * 100, 1) if category_counts else 0
        top_risks.append(f"{cat_label} issues account for {cat_pct}% of all complaints")

    if high_severity_count > 0:
        top_risks.append(f"{high_severity_count} high-severity issues detected requiring immediate action")

    if worst_sku != "N/A":
        top_risks.append(f"'{worst_sku}' is the most problematic product and should be prioritized for review")

    if estimated_impact > 1000:
        label = "Actual" if is_financial_real else "Estimated"
        top_risks.append(f"{label} monthly refund leakage of ${estimated_impact:,.0f}")

    # Build key metrics
    impact_label = "Refund Impact" if is_financial_real else "Est. Refund Impact"
    key_metrics = {
        "Total Reviews Analyzed": str(total),
        "Negative Sentiment": f"{negative_pct}%",
        "Top Complaint": top_category.replace("_", " ").title(),
        "High Severity Issues": str(high_severity_count),
        impact_label: f"${estimated_impact:,.0f}",
    }

    # Build summary text
    impact_qualifier = "" if is_financial_real else "an estimated "
    summary_parts = []
    summary_parts.append(
        f"Analysis of {total} customer reviews reveals {negative_pct}% negative sentiment "
        f"with {impact_qualifier}monthly refund impact of ${estimated_impact:,.0f}."
    )

    if top_category != "N/A":
        cat_label = top_category.replace("_", " ")
        summary_parts.append(
            f"The primary complaint driver is {cat_label}, requiring immediate operational attention."
        )

    if worst_sku != "N/A":
        summary_parts.append(
            f"'{worst_sku}' is the most problematic product and should be prioritized for quality review."
        )

    if top_issues:
        issues_str = ", ".join(f'"{i["issue"]}"' for i in top_issues[:3])
        summary_parts.append(f"Recurring patterns include {issues_str}.")

    if len(sku_intelligence) > 3:
        high_loss_skus = [s for s in sku_intelligence if s.estimated_loss > 100]
        if high_loss_skus:
            summary_parts.append(
                f"{len(high_loss_skus)} products show significant refund risk "
                f"and warrant immediate investigation."
            )

    summary = " ".join(summary_parts)

    return ExecutiveSummary(
        summary=summary,
        top_risks=top_risks[:5],
        key_metrics=key_metrics,
    )


def _generate_insight_texts(
    analyses: list[ReviewAnalysis],
    category_counts: Counter,
    sentiment_counts: Counter,
    total: int,
    data_availability: DataAvailability | None = None,
) -> list[InsightResponse]:
    insights: list[InsightResponse] = []
    if total == 0:
        return insights
    avail = data_availability or DataAvailability()

    # Filter to complaint categories for insights
    complaint_categories = {
        k: v for k, v in category_counts.items()
        if k not in ("positive", "neutral", "unknown")
    }

    # Top category insight
    if complaint_categories:
        top_cat, top_count = Counter(complaint_categories).most_common(1)[0]
        pct = round((top_count / total) * 100, 1)
        insights.append(
            InsightResponse(
                title=f"{top_cat.replace('_', ' ').title()} Issues Dominant",
                description=f"{pct}% of reviews mention {top_cat.replace('_', ' ')} issues.",
                severity=SeverityEnum.high if pct > 40 else SeverityEnum.medium,
            )
        )

    # High severity insight
    high_severity = sum(1 for a in analyses if a.severity.value == "high")
    if high_severity > 0:
        pct = round((high_severity / total) * 100, 1)
        insights.append(
            InsightResponse(
                title="Critical Issues Detected",
                description=f"{pct}% of reviews contain high-severity issues requiring immediate attention.",
                severity=SeverityEnum.high,
            )
        )

    # Negative sentiment insight
    neg = sentiment_counts.get("negative", 0)
    if neg > 0:
        pct = round((neg / total) * 100, 1)
        insights.append(
            InsightResponse(
                title="Negative Sentiment Alert",
                description=f"{pct}% of reviews express negative sentiment toward your products.",
                severity=SeverityEnum.high if pct > 50 else SeverityEnum.medium,
            )
        )

    # Recurring issue pattern
    issue_counts = Counter(a.issue for a in analyses)
    if issue_counts:
        top_issue, issue_count = issue_counts.most_common(1)[0]
        if issue_count > 1:
            insights.append(
                InsightResponse(
                    title="Recurring Issue Pattern",
                    description=f'"{top_issue}" appears in {issue_count} reviews — investigate this pattern.',
                    severity=SeverityEnum.medium,
                )
            )

    # Secondary category insight
    if len(complaint_categories) > 1:
        sorted_cats = Counter(complaint_categories).most_common()
        second_cat, second_count = sorted_cats[1]
        pct = round((second_count / total) * 100, 1)
        insights.append(
            InsightResponse(
                title=f"{second_cat.replace('_', ' ').title()} Also Notable",
                description=f"{pct}% of reviews relate to {second_cat.replace('_', ' ')} problems.",
                severity=SeverityEnum.low if pct < 20 else SeverityEnum.medium,
            )
        )

    # Revenue impact insight
    avg_order_value = 45.0
    neg_count = sentiment_counts.get("negative", 0)
    estimated_loss = round(neg_count * avg_order_value, 2)
    if estimated_loss > 0:
        qualifier = "" if avail.has_refund_amount else " (estimated)"
        insights.append(
            InsightResponse(
                title="Revenue Leakage Detected",
                description=f"${estimated_loss:,.0f} in monthly refund leakage based on negative review patterns{qualifier}.",
                severity=SeverityEnum.high if estimated_loss > 5000 else SeverityEnum.medium,
            )
        )

    # Data availability warnings as insights
    if not avail.has_refund_amount and not avail.has_order_value:
        insights.append(
            InsightResponse(
                title="Financial Data Unavailable",
                description="Revenue metrics are estimated using $45 avg order value. Upload refund_amount or order_value columns for real financial intelligence.",
                severity=SeverityEnum.low,
            )
        )
    if not avail.has_date:
        insights.append(
            InsightResponse(
                title="Trend Data Simulated",
                description="Time-based trends are approximated from row ordering. Upload a date column for real historical analytics.",
                severity=SeverityEnum.low,
            )
        )

    return insights


def _generate_recommendations(
    category_counts: Counter,
    reviews: list[ReviewInput] | None = None,
    analyses: list[ReviewAnalysis] | None = None,
) -> list[RecommendationResponse]:
    recommendations: list[RecommendationResponse] = []
    seen_titles: set[str] = set()

    # Category-based recommendations
    for category, _ in category_counts.most_common():
        for rec in CATEGORY_RECOMMENDATIONS.get(category, []):
            if rec.title not in seen_titles:
                recommendations.append(rec)
                seen_titles.add(rec.title)

    # SKU-specific recommendations
    if reviews and analyses:
        product_negatives: dict[str, int] = {}
        for review, analysis in zip(reviews, analyses):
            if analysis.analysis_status == AnalysisStatusEnum.success and analysis.sentiment.value == "negative":
                product_negatives[review.product] = product_negatives.get(review.product, 0) + 1

        if product_negatives:
            worst_product = max(product_negatives, key=product_negatives.get)
            worst_count = product_negatives[worst_product]
            total_neg = sum(product_negatives.values())
            pct = round(worst_count / total_neg * 100, 1) if total_neg > 0 else 0

            if pct > 15:
                title = f"Investigate '{worst_product}'"
                if title not in seen_titles:
                    recommendations.append(
                        RecommendationResponse(
                            title=title,
                            description=f"This product accounts for {pct}% of all negative reviews. Conduct a deep product and supplier review.",
                            priority=SeverityEnum.high,
                        )
                    )
                    seen_titles.add(title)

    return recommendations[:10]
