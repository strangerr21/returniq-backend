"""AI Root Cause Engine — infers operational root causes from analysis data.

This engine analyzes patterns across clusters, SKU intelligence, and severity
concentrations to generate higher-level operational insights. It uses
deterministic pattern-matching augmented by the existing AI pipeline data —
no additional LLM calls are made here.

The root cause engine AUGMENTS deterministic analytics, it does NOT replace them.
"""

import logging
from collections import Counter

from app.schemas.schemas import ReviewAnalysis, ReviewInput, AnalysisStatusEnum

logger = logging.getLogger(__name__)


def analyze_root_causes(
    reviews: list[ReviewInput],
    analyses: list[ReviewAnalysis],
    clusters: list[dict],
) -> dict:
    """Analyze patterns to infer operational root causes.

    Returns:
    {
        "root_causes": [...],
        "operational_risks": [...],
        "supplier_signals": [...],
        "recommendations": [...],
    }
    """
    successful = [
        (r, a) for r, a in zip(reviews, analyses)
        if a.analysis_status == AnalysisStatusEnum.success
    ]

    if not successful:
        return {
            "root_causes": [],
            "operational_risks": [],
            "supplier_signals": [],
            "recommendations": [],
        }

    root_causes = []
    operational_risks = []
    supplier_signals = []
    recommendations = []

    # ── Pattern 1: Category concentration ────────────────────────────────

    category_counts = Counter(a.category.value for _, a in successful)
    total = len(successful)

    for cat, count in category_counts.most_common():
        pct = round(count / total * 100, 1)
        if pct >= 40 and cat not in ("positive", "neutral", "unknown"):
            root_causes.append({
                "type": "category_concentration",
                "severity": "high",
                "title": f"Systemic {cat.replace('_', ' ').title()} Issue",
                "description": (
                    f"{pct}% of complaints are {cat.replace('_', ' ')} related, "
                    f"suggesting a systemic operational issue rather than isolated incidents."
                ),
                "affected_reviews": count,
                "confidence": min(0.95, pct / 100 + 0.3),
            })

    # ── Pattern 2: SKU-specific severity concentration ───────────────────

    sku_data: dict[str, dict] = {}
    for review, analysis in successful:
        product = review.product
        if product not in sku_data:
            sku_data[product] = {"total": 0, "negative": 0, "high_severity": 0, "categories": []}
        sku_data[product]["total"] += 1
        if analysis.sentiment.value == "negative":
            sku_data[product]["negative"] += 1
        if analysis.severity.value == "high":
            sku_data[product]["high_severity"] += 1
        sku_data[product]["categories"].append(analysis.category.value)

    for product, data in sku_data.items():
        if data["total"] >= 3:
            neg_rate = data["negative"] / data["total"]
            if neg_rate >= 0.7:
                top_cat = Counter(data["categories"]).most_common(1)[0][0]
                root_causes.append({
                    "type": "sku_quality_failure",
                    "severity": "high",
                    "title": f"Product Quality Failure: {product}",
                    "description": (
                        f"'{product}' has {round(neg_rate * 100)}% negative sentiment "
                        f"across {data['total']} reviews, primarily in {top_cat.replace('_', ' ')}. "
                        f"This suggests a specific product-level defect."
                    ),
                    "affected_reviews": data["total"],
                    "confidence": min(0.9, neg_rate),
                })
            if data["high_severity"] >= 2:
                operational_risks.append({
                    "type": "high_severity_concentration",
                    "severity": "high",
                    "title": f"High-Severity Cluster: {product}",
                    "description": (
                        f"{data['high_severity']} high-severity issues on '{product}' "
                        f"indicate potential safety or critical quality concerns."
                    ),
                    "affected_reviews": data["high_severity"],
                })

    # ── Pattern 3: Cross-SKU issue patterns (supplier signal) ────────────

    if clusters:
        large_clusters = [c for c in clusters if c["member_count"] >= 3]
        for cluster in large_clusters:
            # Check if the cluster spans multiple products
            cluster_issues_set = set(cluster.get("member_issues", []))
            affected_products = set()
            for review, analysis in successful:
                if analysis.issue in cluster_issues_set:
                    affected_products.add(review.product)

            if len(affected_products) >= 2:
                supplier_signals.append({
                    "type": "cross_sku_pattern",
                    "severity": "medium",
                    "title": f"Cross-Product Pattern: {cluster['label']}",
                    "description": (
                        f"'{cluster['label']}' affects {len(affected_products)} different products "
                        f"({cluster['member_count']} total mentions). "
                        f"This cross-product pattern suggests a shared supplier or manufacturing issue."
                    ),
                    "affected_products": list(affected_products)[:10],
                    "cluster_size": cluster["member_count"],
                })

    # ── Pattern 4: Negative sentiment dominance ──────────────────────────

    sentiment_counts = Counter(a.sentiment.value for _, a in successful)
    neg_count = sentiment_counts.get("negative", 0)
    neg_pct = round(neg_count / total * 100, 1) if total > 0 else 0

    if neg_pct >= 60:
        operational_risks.append({
            "type": "sentiment_crisis",
            "severity": "critical",
            "title": "Customer Sentiment Crisis",
            "description": (
                f"{neg_pct}% negative sentiment across {total} analyzed reviews. "
                f"This level indicates systemic customer dissatisfaction "
                f"requiring immediate executive attention."
            ),
            "affected_reviews": neg_count,
        })

    # ── Pattern 5: High severity prevalence ──────────────────────────────

    severity_counts = Counter(a.severity.value for _, a in successful)
    high_count = severity_counts.get("high", 0)
    high_pct = round(high_count / total * 100, 1) if total > 0 else 0

    if high_pct >= 30:
        operational_risks.append({
            "type": "severity_escalation",
            "severity": "high",
            "title": "High-Severity Issue Escalation",
            "description": (
                f"{high_pct}% of issues are high-severity ({high_count} of {total}). "
                f"This exceeds normal thresholds and suggests quality control gaps."
            ),
            "affected_reviews": high_count,
        })

    # ── Generate recommendations from root causes ────────────────────────

    if any(rc["type"] == "category_concentration" for rc in root_causes):
        concentrated_cat = next(
            rc for rc in root_causes if rc["type"] == "category_concentration"
        )
        recommendations.append({
            "priority": "high",
            "title": f"Investigate {concentrated_cat['title']}",
            "description": (
                f"With {concentrated_cat['affected_reviews']} reviews affected, "
                f"conduct a focused operational audit on this issue category."
            ),
            "source": "root_cause_engine",
        })

    if supplier_signals:
        recommendations.append({
            "priority": "high",
            "title": "Supplier Quality Audit Required",
            "description": (
                f"Cross-product patterns detected across {len(supplier_signals)} issue clusters. "
                f"Review shared suppliers and manufacturing processes."
            ),
            "source": "root_cause_engine",
        })

    if any(r["type"] == "sentiment_crisis" for r in operational_risks):
        recommendations.append({
            "priority": "critical",
            "title": "Immediate Customer Experience Review",
            "description": (
                "Negative sentiment exceeds 60%. Conduct emergency review of "
                "product quality, fulfillment, and customer support processes."
            ),
            "source": "root_cause_engine",
        })

    logger.info(
        f"ROOT CAUSE ENGINE: {len(root_causes)} root causes, "
        f"{len(operational_risks)} risks, {len(supplier_signals)} supplier signals"
    )

    return {
        "root_causes": root_causes,
        "operational_risks": operational_risks,
        "supplier_signals": supplier_signals,
        "recommendations": recommendations,
    }
