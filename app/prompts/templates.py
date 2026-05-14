REVIEW_ANALYSIS_PROMPT = """You are an AI analyst for eCommerce product returns and reviews.
Analyze the following product review and extract structured data.

Product: {product}
Review: {review}
Rating: {rating}
Return Reason: {return_reason}

## Few-shot Examples:

Example 1:
Product: Running Shoes - Size 10
Review: "These shoes are way too tight. I ordered my usual size but they pinch my toes."
Rating: 2
Return Reason: Too small
Output: {{"category": "sizing", "issue": "shoes run too tight", "severity": "high", "sentiment": "negative", "confidence": 0.95}}

Example 2:
Product: Wireless Headphones
Review: "Amazing sound quality! Battery lasts forever. Best purchase I've made."
Rating: 5
Return Reason: N/A
Output: {{"category": "positive", "issue": "excellent product satisfaction", "severity": "low", "sentiment": "positive", "confidence": 0.97}}

Example 3:
Product: Cotton T-Shirt - Blue
Review: "The color is nothing like the picture. Online it looked navy but it's more of a grey."
Rating: 2
Return Reason: Not as pictured
Output: {{"category": "color_mismatch", "issue": "color differs from product photos", "severity": "medium", "sentiment": "negative", "confidence": 0.92}}

Now analyze the review above. You MUST respond with ONLY valid JSON matching this exact schema:
{{
  "category": "<one of: sizing, quality, delivery, packaging, color_mismatch, damaged_item, positive, neutral, unknown>",
  "issue": "<brief description of the specific issue, 3-8 words>",
  "severity": "<one of: low, medium, high>",
  "sentiment": "<one of: positive, neutral, negative>",
  "confidence": <float between 0.0 and 1.0>
}}

Rules:
- category MUST be exactly one of: sizing, quality, delivery, packaging, color_mismatch, damaged_item, positive, neutral, unknown
- severity MUST be exactly one of: low, medium, high
- sentiment MUST be exactly one of: positive, neutral, negative
- confidence should reflect how certain you are about the classification (0.0 = uncertain, 1.0 = fully certain)
- For positive reviews with no complaints, use category "positive" with severity "low"
- For neutral/ambiguous reviews, use category "neutral" with appropriate confidence
- issue must be a concise 3-8 word description of the specific problem
- Respond with ONLY the JSON object, no markdown, no explanation

JSON:"""

BATCH_ANALYSIS_PROMPT = """You are an AI analyst for eCommerce product returns and reviews.
Analyze each of the following product reviews and extract structured data.

Reviews:
{reviews_text}

## Few-shot Example Output:
[
  {{"category": "sizing", "issue": "runs very small in chest", "severity": "high", "sentiment": "negative", "confidence": 0.94}},
  {{"category": "positive", "issue": "great product quality", "severity": "low", "sentiment": "positive", "confidence": 0.96}}
]

You MUST respond with ONLY a valid JSON array. Each element must match this schema:
{{
  "category": "<one of: sizing, quality, delivery, packaging, color_mismatch, damaged_item, positive, neutral, unknown>",
  "issue": "<brief description of the specific issue, 3-8 words>",
  "severity": "<one of: low, medium, high>",
  "sentiment": "<one of: positive, neutral, negative>",
  "confidence": <float between 0.0 and 1.0>
}}

Rules:
- category MUST be exactly one of: sizing, quality, delivery, packaging, color_mismatch, damaged_item, positive, neutral, unknown
- severity MUST be exactly one of: low, medium, high
- sentiment MUST be exactly one of: positive, neutral, negative
- confidence should reflect how certain you are (0.0 = uncertain, 1.0 = fully certain)
- For positive reviews, use category "positive" with severity "low"
- Return exactly {count} items in the array, one per review in order
- Respond with ONLY the JSON array, no markdown, no explanation

JSON:"""

EXECUTIVE_SUMMARY_PROMPT = """You are a senior eCommerce intelligence analyst writing an executive briefing for a merchant.

Based on the following analysis data, write a concise executive summary (3-5 sentences) highlighting:
- The most critical operational risks
- Key complaint drivers and their business impact
- Actionable next steps

Data:
- Total Reviews: {total_reviews}
- Negative Sentiment: {negative_pct}%
- Top Complaint Category: {top_category} ({top_category_pct}%)
- High Severity Issues: {high_severity_count}
- Estimated Monthly Refund Impact: ${estimated_impact}
- Most Problematic Product: {worst_sku}
- Top Issues: {top_issues}

Write the summary in a professional, direct tone. Focus on business impact and actionable recommendations.
Do NOT use bullet points or markdown. Write in flowing paragraph form.

Summary:"""
