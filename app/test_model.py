import truststore
truststore.inject_into_ssl()

import httpx
from openai import OpenAI

client = OpenAI(
    base_url="https://router.huggingface.co/v1",
    api_key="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",
    http_client=httpx.Client()
)

response = client.chat.completions.create(
    model="microsoft/Phi-4-mini-instruct:fastest",
    messages=[
        {
            "role": "user",
            "content": """
Classify this eCommerce review.

Review:
"Medium size runs too small around shoulders."

Return STRICT JSON ONLY.

Schema:
{
  "category": "...",
  "issue": "...",
  "severity": "...",
  "sentiment": "...",
  "confidence": 0.0
}
"""
        }
    ],
    temperature=0.1,
    max_tokens=50
)

print(response.choices[0].message.content)