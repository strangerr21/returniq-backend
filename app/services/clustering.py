"""Semantic Issue Clustering — groups similar issue strings into normalized clusters.

Uses text similarity (Levenshtein-like token overlap) to cluster issues without
requiring external embedding models. This keeps the clustering fast, deterministic,
and dependency-free.
"""

import logging
import re
from collections import Counter

from app.schemas.schemas import ReviewAnalysis, AnalysisStatusEnum

logger = logging.getLogger(__name__)

# Pre-defined semantic groups for common eCommerce issue patterns
SEED_CLUSTERS: dict[str, list[str]] = {
    "Sizing inconsistency": [
        "runs small", "too small", "too tight", "tight fit", "too large",
        "runs large", "size mismatch", "wrong size", "size issue",
        "doesn't fit", "too big", "sizing issue", "size runs",
        "tight around", "loose fit", "sizing off",
    ],
    "Material quality defect": [
        "thin material", "cheap material", "poor quality", "low quality",
        "falls apart", "poor stitching", "stitching issue", "fabric thin",
        "tears easily", "cheaply made", "poor construction", "material quality",
        "bad quality", "flimsy",
    ],
    "Color discrepancy": [
        "color mismatch", "wrong color", "color different", "not as pictured",
        "color looks different", "faded color", "color faded", "color off",
        "different shade",
    ],
    "Shipping/delivery issue": [
        "late delivery", "delayed shipping", "slow delivery", "never arrived",
        "wrong item", "wrong product", "missing item", "delivery issue",
        "took too long", "shipping delay",
    ],
    "Packaging damage": [
        "damaged packaging", "arrived damaged", "broken package", "damaged box",
        "packaging issue", "poor packaging", "crushed", "damaged in transit",
        "box damaged",
    ],
    "Product damage": [
        "arrived broken", "defective", "damaged item", "broken item",
        "product damaged", "broken on arrival", "cracked", "scratched",
        "dented",
    ],
    "Comfort issues": [
        "uncomfortable", "not comfortable", "itchy", "scratchy",
        "irritating", "causes discomfort", "hurts", "painful",
    ],
    "Misleading description": [
        "not as described", "misleading", "false advertising",
        "doesn't match description", "inaccurate description",
        "product not as shown", "different from picture",
    ],
}


def _normalize_text(text: str) -> str:
    """Normalize issue text for comparison."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _token_overlap_score(a: str, b: str) -> float:
    """Compute token overlap similarity between two strings."""
    tokens_a = set(a.split())
    tokens_b = set(b.split())
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    return len(intersection) / min(len(tokens_a), len(tokens_b))


def _match_seed_cluster(issue: str) -> str | None:
    """Try to match an issue to a pre-defined seed cluster."""
    normalized = _normalize_text(issue)
    best_match = None
    best_score = 0.0

    for cluster_label, seed_phrases in SEED_CLUSTERS.items():
        for phrase in seed_phrases:
            score = _token_overlap_score(normalized, phrase)
            # Also check substring containment
            if phrase in normalized or normalized in phrase:
                score = max(score, 0.8)
            if score > best_score and score >= 0.5:
                best_score = score
                best_match = cluster_label

    return best_match


def cluster_issues(analyses: list[ReviewAnalysis]) -> list[dict]:
    """Cluster issues from analyses into semantic groups.

    Returns a list of cluster dicts:
    {
        "label": str,
        "category": str | None,
        "member_count": int,
        "representative_issue": str,
        "member_issues": list[str],
        "severity_score": float,
    }
    """
    # Filter to successful analyses
    successful = [
        a for a in analyses
        if a.analysis_status == AnalysisStatusEnum.success
    ]

    if not successful:
        return []

    # Group issues by cluster label
    cluster_map: dict[str, list[dict]] = {}

    for analysis in successful:
        issue = analysis.issue
        normalized = _normalize_text(issue)

        if not normalized or normalized in ("unspecified issue", "analysis unavailable", "analysis failed"):
            continue

        # Try seed match first
        cluster_label = _match_seed_cluster(issue)

        if not cluster_label:
            # No seed match — try grouping by token overlap with existing clusters
            best_label = None
            best_score = 0.0
            for existing_label, members in cluster_map.items():
                for m in members:
                    score = _token_overlap_score(normalized, _normalize_text(m["issue"]))
                    if score > best_score:
                        best_score = score
                        best_label = existing_label

            if best_score >= 0.5 and best_label:
                cluster_label = best_label
            else:
                # Create new cluster named after the issue
                cluster_label = issue[:80]

        if cluster_label not in cluster_map:
            cluster_map[cluster_label] = []

        cluster_map[cluster_label].append({
            "issue": issue,
            "category": analysis.category.value,
            "severity": analysis.severity.value,
            "sentiment": analysis.sentiment.value,
        })

    # Build cluster output
    severity_weights = {"high": 3.0, "medium": 2.0, "low": 1.0}
    clusters = []

    for label, members in cluster_map.items():
        if len(members) == 0:
            continue

        # Most common category in this cluster
        categories = Counter(m["category"] for m in members)
        top_category = categories.most_common(1)[0][0] if categories else None

        # Representative issue = most frequent exact issue string
        issue_counter = Counter(m["issue"] for m in members)
        representative = issue_counter.most_common(1)[0][0]

        # Severity score = weighted average
        total_weight = sum(severity_weights.get(m["severity"], 1.0) for m in members)
        max_possible = len(members) * 3.0
        severity_score = round(total_weight / max_possible, 2) if max_possible > 0 else 0.0

        clusters.append({
            "label": label,
            "category": top_category,
            "member_count": len(members),
            "representative_issue": representative,
            "member_issues": list(set(m["issue"] for m in members)),
            "severity_score": severity_score,
        })

    # Sort by member count descending
    clusters.sort(key=lambda c: c["member_count"], reverse=True)

    logger.info(f"CLUSTERING: {len(successful)} issues → {len(clusters)} clusters")

    return clusters
