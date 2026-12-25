"""Benchmark strength signal (wave 3 + 3b, refreshed 2026-12-25).

Primary source: LMArena leaderboard dataset (HF lmarena-ai/leaderboard-dataset,
text_style_control overall, publish 2026-12-24, CC BY 4.0 — derived scores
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
  (publish 2026-12-24), raw. Coding ratings run ~51 points above overall
  for the same model — compare coding-to-coding only.
- webdev_rating: LMArena WebDev (Code Arena) overall rating
  (publish 2026-12-23), raw, different pool/scale — stored separately,
  never converted into tier/quality.
models.dev coding cells were deliberately not used: heterogeneous
benchmarks aggregated per cell cannot be normalized honestly.
"""
import math

QUALITY_SOURCE = "lmarena:text_style_control/overall@2026-12-24"
CODING_SOURCE = "lmarena:text_style_control/coding@2026-12-24"
WEBDEV_SOURCE = "lmarena:webdev/overall@2026-12-23"
EPOCH_SOURCE = "epoch:eci@2026-12-18"

LMARENA_RATINGS = {
    "gemini-3.8-flash": 1497.6,
    "gemini-4-hydrogen": 1495.5,
    "kimi-k3": 1487.8,
    "kimi-k3.1-pro": 1480.5,
    "coding-glm-5.3": 1482.6,
    "glm-5.3": 1482.6,
    "gemini-3.6-flash": 1482.5,
    "mimo-v2.6-pro": 1480.7,
    "xiaomi-mimo-v2.6-pro": 1480.7,
    "coding-glm-5.2": 1475.4,
    "glm-5.2": 1475.4,
    "coding-glm-5.3-flash": 1475.0,
    "glm-5.3-flash": 1475.0,
    "coding-glm-5.1": 1465.3,
    "deepseek-v4-pro:0813": 1463.9,
    "deepseek-v4-pro-0813": 1463.9,
    "kimi-k2.6": 1461.5,
    "coding-glm-5": 1457.1,
    "gemini-3.5-flash-lite": 1455.3,
    "gemma-4-31b-it": 1452.4,
    "gemma4:31b": 1452.4,
    "gemma4-31b": 1452.4,
    "mimo-v2.6-flash": 1450.1,
    "xiaomi-mimo-v2.6-flash": 1450.1,
    "qwen3.6-plus-preview": 1442.9,
    "coding-glm-4.7": 1441.5,
    "gemma-4-26b-a4b-it": 1438.0,
    "deepseek-v4-flash": 1435.7,
    "deepseek-v4-flash-0731": 1435.7,
    "deepseek-v4-flash-0731free": 1435.7,
    "qwen-3.8-27b": 1435.0,
    "qwen3.8-27b": 1435.0,
    "mimo-v2.5": 1434.1,
    "gemini-3.1-flash-lite": 1432.9,
    "coding-minimax-m3": 1431.8,
    "minimax-m3": 1431.8,
    "nemotron-3-ultra": 1426.5,
    "nemotron-3-ultra-550b-a55b": 1426.5,
    "coding-glm-4.6": 1424.2,
    "mistral-large-4": 1423.1,
    "nemotron-3.5-super-vl": 1415.2,
    "nemotron-3.5-super-vl-120b-a12b": 1415.2,
    "nemotron-3-5-super-vl": 1415.2,
    "coding-minimax-m2.7": 1414.6,
    "minimax-m2.7": 1414.6,
    "inkling-2-small": 1409.9,
    "mimo-v2-flash": 1391.5,
    "coding-minimax-m2.5": 1390.7,
    "coding-minimax-m2.1": 1384.5,
    "inkling-2-mini": 1368.1,
    "glm-4.7-flash": 1364.6,
    "glm-4-7-flash": 1364.6,
    "nemotron-3-super": 1359.9,
    "gpt-oss-120b": 1351.8,
    "gpt-oss:120b": 1351.8,
    "nemotron-3.5-lightning": 1351.6,
    "nemotron-3.5-lightning-30b-a3b": 1351.6,
    "nemotron-3.5-lightning-free": 1351.6,
    "nemotron-3-5-lightning": 1351.6,
    "coding-minimax-m2": 1343.3,
    "llama-4-scout-17b-16e-instruct": 1321.4,
    "llama-3.3-70b-instruct-fp8-fast": 1318.2,
    "gpt-oss-20b": 1317.7,
    "gpt-oss:20b": 1317.7,
    "mistral-small-3.1-24b-instruct": 1302.5,
    "qwen2.5-coder-32b-instruct": 1270.7,
}


LMARENA_CODING_RATINGS = {
    "kimi-k3.1-pro": 1538.0,
    "mimo-v2.6-pro": 1539.2,
    "xiaomi-mimo-v2.6-pro": 1539.2,
    "kimi-k3": 1536.4,
    "gemini-3.8-flash": 1529.2,
    "coding-glm-5.3-flash": 1528.1,
    "glm-5.3-flash": 1528.1,
    "coding-glm-5.3": 1522.3,
    "glm-5.3": 1522.3,
    "gemini-3.6-flash": 1517.9,
    "kimi-k2.6": 1516.7,
    "gemini-4-hydrogen": 1518.8,
    "coding-glm-5.2": 1515.5,
    "glm-5.2": 1515.5,
    "mimo-v2.6-flash": 1515.1,
    "xiaomi-mimo-v2.6-flash": 1515.1,
    "coding-glm-5.1": 1512.7,
    "deepseek-v4-pro:0813": 1503.2,
    "deepseek-v4-pro-0813": 1503.2,
    "gemini-3.5-flash-lite": 1502.2,
    "gemma-4-31b-it": 1501.9,
    "gemma4:31b": 1501.9,
    "gemma4-31b": 1501.9,
    "qwen-3.8-27b": 1498.7,
    "qwen3.8-27b": 1498.7,
    "coding-glm-5": 1498.1,
    "qwen3.6-plus-preview": 1496.5,
    "mimo-v2.5": 1491.6,
    "coding-minimax-m3": 1490.6,
    "minimax-m3": 1490.6,
    "inkling-2-small": 1484.4,
    "mistral-large-4": 1488.3,
    "deepseek-v4-flash": 1484.2,
    "deepseek-v4-flash-0731": 1484.2,
    "deepseek-v4-flash-0731free": 1484.2,
    "coding-glm-4.7": 1484.0,
    "gemma-4-26b-a4b-it": 1483.4,
    "coding-minimax-m2.7": 1480.2,
    "minimax-m2.7": 1480.2,
    "nemotron-3-ultra": 1473.7,
    "nemotron-3-ultra-550b-a55b": 1473.7,
    "nemotron-3.5-super-vl": 1460.8,
    "nemotron-3.5-super-vl-120b-a12b": 1460.8,
    "nemotron-3-5-super-vl": 1460.8,
    "coding-glm-4.6": 1458.0,
    "gemini-3.1-flash-lite": 1457.3,
    "inkling-2-mini": 1451.5,
    "mimo-v2-flash": 1447.1,
    "coding-minimax-m2.5": 1446.6,
    "coding-minimax-m2.1": 1437.7,
    "nemotron-3.5-lightning": 1427.8,
    "nemotron-3.5-lightning-30b-a3b": 1427.8,
    "nemotron-3.5-lightning-free": 1427.8,
    "nemotron-3-5-lightning": 1427.8,
    "glm-4.7-flash": 1422.3,
    "glm-4-7-flash": 1422.3,
    "nemotron-3-super": 1407.0,
    "gpt-oss-120b": 1389.4,
    "gpt-oss:120b": 1389.4,
    "coding-minimax-m2": 1383.0,
    "gpt-oss-20b": 1368.2,
    "gpt-oss:20b": 1368.2,
    "llama-4-scout-17b-16e-instruct": 1362.1,
    "mistral-small-3.1-24b-instruct": 1360.7,
    "llama-3.3-70b-instruct-fp8-fast": 1345.7,
    "qwen2.5-coder-32b-instruct": 1341.8,
}

LMARENA_WEBDEV_RATINGS = {
    "deepseek-v4.1-flash": 1700.8,
    "deepseek-v4.1-flash-1214": 1700.8,
    "deepseek-v4.1-flash:1214": 1700.8,
    "gemini-4-hydrogen": 1696.7,
    "coding-glm-5.4": 1691.7,
    "glm-5.4": 1691.7,
    "kimi-k3.1-pro": 1681.6,
    "kimi-k3": 1659.4,
    "deepseek-v4.1-flash-1017": 1656.9,
    "deepseek-v4.1-flash:1017": 1656.9,
    "hy4": 1651.9,
    "inkling-2-small": 1638.7,
    "mimo-v2.6-flash": 1635.7,
    "xiaomi-mimo-v2.6-flash": 1635.7,
    "mimo-v2.6-pro": 1624.6,
    "xiaomi-mimo-v2.6-pro": 1624.6,
    "coding-glm-5.3": 1620.0,
    "glm-5.3": 1620.0,
    "ernie-5.5-flash-preview": 1617.0,
    "ergo": 1614.1,
    "coding-glm-5.3-flash": 1612.3,
    "glm-5.3-flash": 1612.3,
    "coding-glm-5.2": 1608.1,
    "glm-5.2": 1608.1,
    "qwen-3.8-27b": 1590.5,
    "qwen3.8-27b": 1590.5,
    "gemini-3.8-flash": 1585.2,
    "deepseek-v4-flash": 1582.0,
    "deepseek-v4-flash-0731": 1582.0,
    "deepseek-v4-flash-0731free": 1582.0,
    "deepseek-v4-pro:0813": 1581.7,
    "deepseek-v4-pro-0813": 1581.7,
    "minimax-m3.1-flash": 1581.6,
    "mistral-large-4": 1571.5,
    "qwen4-35b-a3b": 1563.6,
    "inkling-2-mini": 1559.4,
    "gemini-3.6-flash": 1538.2,
    "muse-spark-open": 1520.9,
    "kimi-k2.6": 1508.6,
    "coding-glm-5.1": 1508.8,
    "coding-minimax-m3": 1484.2,
    "minimax-m3": 1484.2,
    "kimi-k2.7-code": 1474.9,
    "qwen3.6-plus-preview": 1462.4,
    "mimo-v2.5": 1438.2,
    "coding-glm-4.7": 1435.7,
    "gemini-3.5-flash-lite": 1435.3,
    "coding-glm-5": 1435.0,
    "nemotron-3.5-super-vl": 1407.1,
    "nemotron-3.5-super-vl-120b-a12b": 1407.1,
    "nemotron-3-5-super-vl": 1407.1,
    "coding-minimax-m2.7": 1398.3,
    "minimax-m2.7": 1398.3,
    "coding-minimax-m2.5": 1386.2,
    "coding-minimax-m2.1": 1384.1,
    "gemma-4-31b-it": 1371.1,
    "gemma4:31b": 1371.1,
    "gemma4-31b": 1371.1,
    "gemma-4-26b-a4b-it": 1357.4,
    "coding-glm-4.6": 1341.7,
    "mimo-v2-flash": 1332.3,
    "coding-minimax-m2": 1298.8,
    "gemini-3.1-flash-lite": 1256.4,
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


def _folded(table: dict) -> dict:
    """Snapshot tables keep the spellings they were generated with
    (glm-4.7-flash, gpt-oss:20b); canonical_id folds dot/colon to dash,
    so lookups fold the keys the same way. Alias keys for the other
    spelling carry identical values, so folding never collides."""
    return {k.replace(".", "-").replace(":", "-"): v
            for k, v in table.items()}


_RATINGS = _folded(LMARENA_RATINGS)
_ECI = _folded(EPOCH_ECI)
_CODING = _folded(LMARENA_CODING_RATINGS)
_WEBDEV = _folded(LMARENA_WEBDEV_RATINGS)


def quality_for(canonical_id: str) -> dict:
    """{tier, quality_score, quality_source, coding_rating, coding_source,
    webdev_rating, webdev_source} with honest nulls per field."""
    canonical_id = canonical_id.replace(".", "-").replace(":", "-")
    rating = _RATINGS.get(canonical_id)
    if rating is not None:
        tier, score, source = _tier(rating), _elo_score(rating), QUALITY_SOURCE
    elif canonical_id in _ECI:
        rating_eq = 4.981 * _ECI[canonical_id] + 691.5
        tier, score, source = _tier(rating_eq), _elo_score(rating_eq), EPOCH_SOURCE
    else:
        tier = score = source = None
    coding = _CODING.get(canonical_id)
    webdev = _WEBDEV.get(canonical_id)
    return {
        "tier": tier,
        "quality_score": score,
        "quality_source": source,
        "coding_rating": coding,
        "coding_source": CODING_SOURCE if coding is not None else None,
        "webdev_rating": webdev,
        "webdev_source": WEBDEV_SOURCE if webdev is not None else None,
    }
