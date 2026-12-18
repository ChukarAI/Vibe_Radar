"""Benchmark strength signal (wave 3, 2026-12-18).

Primary source: LMArena leaderboard dataset (HF lmarena-ai/leaderboard-dataset,
text_style_control overall, publish 2026-12-15, CC BY 4.0 — derived scores
republished with this credit). Ratings below are that snapshot, keyed by
canonical_id. Refresh = re-fetch the parquet and regenerate this table;
never edit a rating by hand and never infer one from name/parameter count.
Uncovered models stay honestly empty (tier/quality None).

quality_score = 1 / (1 + 10^(-(rating-1400)/400)) — Elo expected-score
transform vs a fixed 1400 anchor. Tier: strong >= 1450, standard
1350-1449, weak < 1350. `mistral-medium` is excluded: the arena row is the
old Mistral Medium, identity unconfirmed for the catalog entry.
"""
import math

QUALITY_SOURCE = "lmarena:text_style_control/overall@2026-12-15"

LMARENA_RATINGS = {
    "gemini-3.8-flash": 1496.3,
    "gemini-4-hydrogen": 1494.9,
    "kimi-k3": 1487.9,
    "kimi-k3.1-pro": 1483.5,
    "gemini-3.6-flash": 1482.3,
    "coding-glm-5.3": 1481.5,
    "glm-5.3": 1481.5,
    "mimo-v2.6-pro": 1480.3,
    "xiaomi-mimo-v2.6-pro": 1480.3,
    "coding-glm-5.2": 1475.2,
    "glm-5.2": 1475.2,
    "coding-glm-5.3-flash": 1474.4,
    "glm-5.3-flash": 1474.4,
    "coding-glm-5.1": 1465.0,
    "deepseek-v4-pro:0813": 1463.8,
    "kimi-k2.6": 1461.3,
    "coding-glm-5": 1457.5,
    "gemini-3.5-flash-lite": 1455.0,
    "gemma-4-31b-it": 1452.4,
    "gemma4:31b": 1452.4,
    "mimo-v2.6-flash": 1449.8,
    "xiaomi-mimo-v2.6-flash": 1449.8,
    "qwen3.6-plus-preview": 1443.1,
    "coding-glm-4.7": 1441.5,
    "gemma-4-26b-a4b-it": 1437.9,
    "deepseek-v4-flash": 1435.6,
    "deepseek-v4-flash-0731": 1435.6,
    "deepseek-v4-flash-0731free": 1435.6,
    "qwen-3.8-27b": 1434.9,
    "qwen3.8-27b": 1434.9,
    "mimo-v2.5": 1434.2,
    "gemini-3.1-flash-lite": 1433.0,
    "coding-minimax-m3": 1432.5,
    "minimax-m3": 1432.5,
    "nemotron-3-ultra": 1426.8,
    "nemotron-3-ultra-550b-a55b": 1426.8,
    "mistral-large-4": 1424.6,
    "coding-glm-4.6": 1424.3,
    "nemotron-3.5-super-vl": 1415.1,
    "nemotron-3.5-super-vl-120b-a12b": 1415.1,
    "coding-minimax-m2.7": 1414.7,
    "minimax-m2.7": 1414.7,
    "inkling-2-small": 1411.7,
    "mimo-v2-flash": 1391.6,
    "coding-minimax-m2.5": 1390.8,
    "coding-minimax-m2.1": 1384.5,
    "inkling-2-mini": 1366.1,
    "glm-4.7-flash": 1364.9,
    "nemotron-3-super": 1359.9,
    "gpt-oss-120b": 1351.7,
    "gpt-oss:120b": 1351.7,
    "nemotron-3.5-lightning": 1351.2,
    "nemotron-3.5-lightning-30b-a3b": 1351.2,
    "nemotron-3.5-lightning-free": 1351.2,
    "coding-minimax-m2": 1343.3,
    "llama-4-scout-17b-16e-instruct": 1321.4,
    "llama-3.3-70b-instruct-fp8-fast": 1318.2,
    "gpt-oss-20b": 1317.5,
    "gpt-oss:20b": 1317.5,
    "mistral-small-3.1-24b-instruct": 1302.6,
    "qwen2.5-coder-32b-instruct": 1270.7,
}


def quality_for(canonical_id: str) -> dict:
    """{tier, quality_score, quality_source} or honest nulls."""
    rating = LMARENA_RATINGS.get(canonical_id)
    if rating is None:
        return {"tier": None, "quality_score": None, "quality_source": None}
    score = 1.0 / (1.0 + math.pow(10.0, -(rating - 1400) / 400))
    tier = "strong" if rating >= 1450 else "standard" if rating >= 1350 else "weak"
    return {
        "tier": tier,
        "quality_score": round(score, 4),
        "quality_source": QUALITY_SOURCE,
    }
