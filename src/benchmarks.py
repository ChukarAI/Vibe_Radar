"""Benchmark strength signal (wave 3 + 3b, 2026-12-18).

Primary source: LMArena leaderboard dataset (HF lmarena-ai/leaderboard-dataset,
text_style_control overall, publish 2026-12-15, CC BY 4.0 — derived scores
republished with this credit). Ratings below are that snapshot, keyed by
canonical_id. Refresh = re-fetch the parquet and regenerate these tables;
never edit a rating by hand and never infer one from name/parameter count.
Uncovered models stay honestly empty (tier/quality None).
`mistral-medium` is excluded everywhere: arena/Epoch rows are older Mistral
Medium variants, identity unconfirmed for the catalog entry.

quality_score = 1 / (1 + 10^(-(rating-1400)/400)) — Elo expected-score
transform vs a fixed 1400 anchor. Tier: strong >= 1450, standard
1350-1449, weak < 1350.

Wave 3b supplements (additive, scales never blended silently):
- Epoch AI ECI (epoch.ai/data/benchmark_data.zip, fetched 2026-12-18,
  CC BY 4.0 for Epoch's own data) fills tier/quality only where LMArena
  overall is missing. ECI is mapped to a rating-equivalent by the linear
  fit on the 38 canonical_ids present in both sources
  (rating_eq = 4.981 * ECI + 691.5, residual sd 29.6 rating points), then
  the same transform/thresholds apply. quality_source names Epoch, so a
  consumer can tell calibrated values from direct LMArena ones.
- coding_rating: LMArena text_style_control category=coding rating
  (publish 2026-12-15), raw. Coding ratings run ~51 points above overall
  for the same model — compare coding-to-coding only.
- webdev_rating: LMArena WebDev (Code Arena) overall rating
  (publish 2026-12-15), raw, different pool/scale — stored separately,
  never converted into tier/quality.
models.dev coding cells were deliberately not used: heterogeneous
benchmarks aggregated per cell cannot be normalized honestly.
"""
import math

QUALITY_SOURCE = "lmarena:text_style_control/overall@2026-12-15"
CODING_SOURCE = "lmarena:text_style_control/coding@2026-12-15"
WEBDEV_SOURCE = "lmarena:webdev/overall@2026-12-15"
EPOCH_SOURCE = "epoch:eci@2026-12-18"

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


LMARENA_CODING_RATINGS = {
    "mimo-v2.6-pro": 1538.6,
    "xiaomi-mimo-v2.6-pro": 1538.6,
    "kimi-k3": 1537.1,
    "kimi-k3.1-pro": 1535.0,
    "gemini-3.8-flash": 1530.2,
    "coding-glm-5.3-flash": 1527.3,
    "glm-5.3-flash": 1527.3,
    "coding-glm-5.3": 1522.6,
    "glm-5.3": 1522.6,
    "gemini-3.6-flash": 1517.8,
    "kimi-k2.6": 1516.4,
    "gemini-4-hydrogen": 1515.7,
    "coding-glm-5.2": 1515.2,
    "glm-5.2": 1515.2,
    "mimo-v2.6-flash": 1513.3,
    "xiaomi-mimo-v2.6-flash": 1513.3,
    "coding-glm-5.1": 1512.4,
    "deepseek-v4-pro:0813": 1503.2,
    "gemini-3.5-flash-lite": 1502.4,
    "gemma-4-31b-it": 1502.3,
    "gemma4:31b": 1502.3,
    "qwen-3.8-27b": 1498.9,
    "qwen3.8-27b": 1498.9,
    "coding-glm-5": 1498.7,
    "qwen3.6-plus-preview": 1496.5,
    "mimo-v2.5": 1491.3,
    "coding-minimax-m3": 1490.2,
    "minimax-m3": 1490.2,
    "mistral-large-4": 1488.7,
    "inkling-2-small": 1487.0,
    "coding-glm-4.7": 1484.0,
    "deepseek-v4-flash": 1483.9,
    "deepseek-v4-flash-0731": 1483.9,
    "deepseek-v4-flash-0731free": 1483.9,
    "gemma-4-26b-a4b-it": 1483.3,
    "coding-minimax-m2.7": 1480.1,
    "minimax-m2.7": 1480.1,
    "nemotron-3-ultra": 1473.8,
    "nemotron-3-ultra-550b-a55b": 1473.8,
    "nemotron-3.5-super-vl": 1460.8,
    "nemotron-3.5-super-vl-120b-a12b": 1460.8,
    "coding-glm-4.6": 1458.1,
    "gemini-3.1-flash-lite": 1457.4,
    "inkling-2-mini": 1452.2,
    "mimo-v2-flash": 1447.2,
    "coding-minimax-m2.5": 1446.3,
    "coding-minimax-m2.1": 1438.1,
    "nemotron-3.5-lightning": 1427.3,
    "nemotron-3.5-lightning-30b-a3b": 1427.3,
    "nemotron-3.5-lightning-free": 1427.3,
    "glm-4.7-flash": 1422.4,
    "nemotron-3-super": 1407.4,
    "gpt-oss-120b": 1389.4,
    "gpt-oss:120b": 1389.4,
    "coding-minimax-m2": 1383.0,
    "gpt-oss-20b": 1367.9,
    "gpt-oss:20b": 1367.9,
    "llama-4-scout-17b-16e-instruct": 1361.9,
    "mistral-small-3.1-24b-instruct": 1360.7,
    "llama-3.3-70b-instruct-fp8-fast": 1345.7,
    "qwen2.5-coder-32b-instruct": 1341.8,
}

LMARENA_WEBDEV_RATINGS = {
    "deepseek-v4.1-flash": 1709.6,
    "deepseek-v4.1-flash-1214": 1709.6,
    "deepseek-v4.1-flash:1214": 1709.6,
    "gemini-4-hydrogen": 1700.5,
    "coding-glm-5.4": 1690.7,
    "glm-5.4": 1690.7,
    "kimi-k3.1-pro": 1683.3,
    "kimi-k3": 1660.1,
    "deepseek-v4.1-flash-1017": 1656.2,
    "deepseek-v4.1-flash:1017": 1656.2,
    "hy4": 1651.7,
    "inkling-2-small": 1639.1,
    "mimo-v2.6-flash": 1635.1,
    "xiaomi-mimo-v2.6-flash": 1635.1,
    "mimo-v2.6-pro": 1626.0,
    "xiaomi-mimo-v2.6-pro": 1626.0,
    "coding-glm-5.3": 1621.7,
    "glm-5.3": 1621.7,
    "ernie-5.5-flash-preview": 1617.0,
    "coding-glm-5.3-flash": 1612.7,
    "glm-5.3-flash": 1612.7,
    "ergo": 1612.5,
    "coding-glm-5.2": 1607.9,
    "glm-5.2": 1607.9,
    "qwen-3.8-27b": 1590.5,
    "qwen3.8-27b": 1590.5,
    "gemini-3.8-flash": 1584.5,
    "deepseek-v4-flash": 1582.4,
    "deepseek-v4-flash-0731": 1582.4,
    "deepseek-v4-flash-0731free": 1582.4,
    "deepseek-v4-pro:0813": 1581.8,
    "minimax-m3.1-flash": 1581.7,
    "mistral-large-4": 1571.6,
    "qwen4-35b-a3b": 1564.8,
    "inkling-2-mini": 1559.8,
    "gemini-3.6-flash": 1537.7,
    "muse-spark-open": 1523.8,
    "kimi-k2.6": 1509.0,
    "coding-glm-5.1": 1508.5,
    "coding-minimax-m3": 1484.4,
    "minimax-m3": 1484.4,
    "kimi-k2.7-code": 1474.5,
    "qwen3.6-plus-preview": 1462.3,
    "mimo-v2.5": 1438.4,
    "coding-glm-4.7": 1435.7,
    "coding-glm-5": 1435.2,
    "gemini-3.5-flash-lite": 1434.7,
    "nemotron-3.5-super-vl": 1404.2,
    "nemotron-3.5-super-vl-120b-a12b": 1404.2,
    "coding-minimax-m2.7": 1398.4,
    "minimax-m2.7": 1398.4,
    "coding-minimax-m2.5": 1386.0,
    "coding-minimax-m2.1": 1384.2,
    "gemma-4-31b-it": 1371.1,
    "gemma4:31b": 1371.1,
    "gemma-4-26b-a4b-it": 1358.0,
    "coding-glm-4.6": 1342.0,
    "mimo-v2-flash": 1331.8,
    "coding-minimax-m2": 1299.1,
    "gemini-3.1-flash-lite": 1256.1,
}

EPOCH_ECI = {
    "gemini-4-hydrogen": 165.58,
    "kimi-k3.1-pro": 160.9,
    "deepseek-v4.1-flash-1017": 158.89,
    "deepseek-v4.1-flash:1017": 158.89,
    "inkling-2-small": 158.87,
    "gemini-3.8-flash": 158.55,
    "kimi-k3": 158.38,
    "coding-glm-5.3": 156.97,
    "glm-5.3": 156.97,
    "deepseek-v4.1-flash": 156.82,
    "deepseek-v4.1-flash-1214": 156.82,
    "deepseek-v4.1-flash:1214": 156.82,
    "coding-glm-5.4": 156.66,
    "glm-5.4": 156.66,
    "deepseek-v4-pro:0813": 155.84,
    "muse-spark-open": 155.56,
    "gemini-3.6-flash": 155.09,
    "mistral-large-4": 154.91,
    "deepseek-v4-flash-0731": 154.32,
    "coding-glm-5.3-flash": 153.64,
    "glm-5.3-flash": 153.64,
    "coding-glm-5.2": 153.1,
    "glm-5.2": 153.1,
    "kimi-k2.6": 151.85,
    "inkling-2-mini": 151.55,
    "qwen-3.8-27b": 151.49,
    "qwen3.8-27b": 151.49,
    "qwen4-35b-a3b": 151.21,
    "kimi-k2.7-code": 151.18,
    "coding-glm-5.1": 150.67,
    "qwen3.6-plus-preview": 148.92,
    "coding-minimax-m3": 148.82,
    "minimax-m3": 148.82,
    "nemotron-3-ultra": 147.32,
    "nemotron-3-ultra-550b-a55b": 147.32,
    "deepseek-v4-flash": 146.79,
    "deepseek-v4-flash-0731free": 146.79,
    "coding-glm-5": 146.48,
    "gemma-4-31b-it": 146.47,
    "gemma4:31b": 146.47,
    "gemini-3.5-flash-lite": 145.48,
    "gemini-3.1-flash-lite": 144.65,
    "coding-glm-4.7": 143.42,
    "gemma-4-26b-a4b-it": 141.77,
    "gpt-oss-120b": 140.29,
    "gpt-oss:120b": 140.29,
    "gpt-oss-20b": 135.13,
    "gpt-oss:20b": 135.13,
}

def _elo_score(rating: float) -> float:
    return round(1.0 / (1.0 + math.pow(10.0, -(rating - 1400) / 400)), 4)


def _tier(rating: float) -> str:
    return "strong" if rating >= 1450 else "standard" if rating >= 1350 else "weak"


def quality_for(canonical_id: str) -> dict:
    """{tier, quality_score, quality_source, coding_rating, coding_source,
    webdev_rating, webdev_source} with honest nulls per field."""
    rating = LMARENA_RATINGS.get(canonical_id)
    if rating is not None:
        tier, score, source = _tier(rating), _elo_score(rating), QUALITY_SOURCE
    elif canonical_id in EPOCH_ECI:
        rating_eq = 4.981 * EPOCH_ECI[canonical_id] + 691.5
        tier, score, source = _tier(rating_eq), _elo_score(rating_eq), EPOCH_SOURCE
    else:
        tier = score = source = None
    coding = LMARENA_CODING_RATINGS.get(canonical_id)
    webdev = LMARENA_WEBDEV_RATINGS.get(canonical_id)
    return {
        "tier": tier,
        "quality_score": score,
        "quality_source": source,
        "coding_rating": coding,
        "coding_source": CODING_SOURCE if coding is not None else None,
        "webdev_rating": webdev,
        "webdev_source": WEBDEV_SOURCE if webdev is not None else None,
    }
