"""Benchmark strength signal (wave 3 + 3b, refreshed 2026-12-30).

Primary source: LMArena leaderboard dataset (HF lmarena-ai/leaderboard-dataset,
text_style_control overall, publish 2026-12-28, CC BY 4.0 — derived scores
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
  (publish 2026-12-28), raw. Coding ratings run ~51 points above overall
  for the same model — compare coding-to-coding only.
- webdev_rating: LMArena WebDev (Code Arena) overall rating
  (publish 2026-12-29), raw, different pool/scale — stored separately,
  never converted into tier/quality.
models.dev coding cells were deliberately not used: heterogeneous
benchmarks aggregated per cell cannot be normalized honestly.
"""
import math

from .model_identity import CANONICAL_ALIASES

QUALITY_SOURCE = "lmarena:text_style_control/overall@2026-12-28"
CODING_SOURCE = "lmarena:text_style_control/coding@2026-12-28"
WEBDEV_SOURCE = "lmarena:webdev/overall@2026-12-29"
EPOCH_SOURCE = "epoch:eci@2026-12-18"

LMARENA_RATINGS = {
    "gemini-3.8-flash": 1498.1,
    "gemini-4-hydrogen": 1498.3,
    "kimi-k3": 1487.6,
    "kimi-k3.1-pro": 1481.1,
    "coding-glm-5.3": 1481.8,
    "glm-5.3": 1481.8,
    "gemini-3.6-flash": 1482.7,
    "mimo-v2.6-pro": 1480.7,
    "xiaomi-mimo-v2.6-pro": 1480.7,
    "coding-glm-5.2": 1475.5,
    "glm-5.2": 1475.5,
    "coding-glm-5.3-flash": 1474.9,
    "glm-5.3-flash": 1474.9,
    "coding-glm-5.1": 1465.4,
    "deepseek-v4-pro:0813": 1463.7,
    "deepseek-v4-pro-0813": 1463.7,
    "kimi-k2.6": 1461.6,
    "coding-glm-5": 1457.0,
    "gemini-3.5-flash-lite": 1455.4,
    "gemma-4-31b-it": 1452.2,
    "gemma4:31b": 1452.2,
    "gemma4-31b": 1452.2,
    "mimo-v2.6-flash": 1450.2,
    "xiaomi-mimo-v2.6-flash": 1450.2,
    "qwen3.6-plus-preview": 1442.9,
    "coding-glm-4.7": 1441.4,
    "gemma-4-26b-a4b-it": 1437.9,
    "deepseek-v4-flash": 1435.7,
    "deepseek-v4-flash-0731": 1435.7,
    "deepseek-v4-flash-0731free": 1435.7,
    "qwen-3.8-27b": 1434.9,
    "qwen3.8-27b": 1434.9,
    "mimo-v2.5": 1433.9,
    "gemini-3.1-flash-lite": 1432.9,
    "coding-minimax-m3": 1431.9,
    "minimax-m3": 1431.9,
    "nemotron-3-ultra": 1426.5,
    "nemotron-3-ultra-550b-a55b": 1426.5,
    "coding-glm-4.6": 1424.3,
    "mistral-large-4": 1424.2,
    "nemotron-3.5-super-vl": 1415.2,
    "nemotron-3.5-super-vl-120b-a12b": 1415.2,
    "nemotron-3-5-super-vl": 1415.2,
    "coding-minimax-m2.7": 1414.8,
    "minimax-m2.7": 1414.8,
    "inkling-2-small": 1409.8,
    "mimo-v2-flash": 1391.5,
    "coding-minimax-m2.5": 1390.7,
    "coding-minimax-m2.1": 1384.5,
    "inkling-2-mini": 1364.2,
    "glm-4.7-flash": 1364.7,
    "glm-4-7-flash": 1364.7,
    "nemotron-3-super": 1359.8,
    "gpt-oss-120b": 1351.8,
    "gpt-oss:120b": 1351.8,
    "nemotron-3.5-lightning": 1351.5,
    "nemotron-3.5-lightning-30b-a3b": 1351.5,
    "nemotron-3.5-lightning-free": 1351.5,
    "nemotron-3-5-lightning": 1351.5,
    "coding-minimax-m2": 1343.2,
    "llama-4-scout-17b-16e-instruct": 1321.5,
    "llama-3.3-70b-instruct-fp8-fast": 1318.2,
    "gpt-oss-20b": 1317.7,
    "gpt-oss:20b": 1317.7,
    "mistral-small-3.1-24b-instruct": 1302.6,
    "qwen2.5-coder-32b-instruct": 1270.7,
}


LMARENA_CODING_RATINGS = {
    "kimi-k3.1-pro": 1542.1,
    "mimo-v2.6-pro": 1539.4,
    "xiaomi-mimo-v2.6-pro": 1539.4,
    "kimi-k3": 1536.9,
    "gemini-3.8-flash": 1528.7,
    "coding-glm-5.3-flash": 1528.1,
    "glm-5.3-flash": 1528.1,
    "coding-glm-5.3": 1521.7,
    "glm-5.3": 1521.7,
    "gemini-3.6-flash": 1518.1,
    "kimi-k2.6": 1516.7,
    "gemini-4-hydrogen": 1519.4,
    "coding-glm-5.2": 1515.2,
    "glm-5.2": 1515.2,
    "mimo-v2.6-flash": 1514.9,
    "xiaomi-mimo-v2.6-flash": 1514.9,
    "coding-glm-5.1": 1512.8,
    "deepseek-v4-pro:0813": 1503.2,
    "deepseek-v4-pro-0813": 1503.2,
    "gemini-3.5-flash-lite": 1502.4,
    "gemma-4-31b-it": 1501.2,
    "gemma4:31b": 1501.2,
    "gemma4-31b": 1501.2,
    "qwen-3.8-27b": 1498.7,
    "qwen3.8-27b": 1498.7,
    "coding-glm-5": 1498.0,
    "qwen3.6-plus-preview": 1496.4,
    "mimo-v2.5": 1491.5,
    "coding-minimax-m3": 1490.6,
    "minimax-m3": 1490.6,
    "inkling-2-small": 1485.8,
    "mistral-large-4": 1486.4,
    "deepseek-v4-flash": 1484.3,
    "deepseek-v4-flash-0731": 1484.3,
    "deepseek-v4-flash-0731free": 1484.3,
    "coding-glm-4.7": 1484.1,
    "gemma-4-26b-a4b-it": 1483.2,
    "coding-minimax-m2.7": 1480.4,
    "minimax-m2.7": 1480.4,
    "nemotron-3-ultra": 1473.4,
    "nemotron-3-ultra-550b-a55b": 1473.4,
    "nemotron-3.5-super-vl": 1461.5,
    "nemotron-3.5-super-vl-120b-a12b": 1461.5,
    "nemotron-3-5-super-vl": 1461.5,
    "coding-glm-4.6": 1458.1,
    "gemini-3.1-flash-lite": 1457.2,
    "inkling-2-mini": 1447.4,
    "mimo-v2-flash": 1447.1,
    "coding-minimax-m2.5": 1446.6,
    "coding-minimax-m2.1": 1437.8,
    "nemotron-3.5-lightning": 1427.5,
    "nemotron-3.5-lightning-30b-a3b": 1427.5,
    "nemotron-3.5-lightning-free": 1427.5,
    "nemotron-3-5-lightning": 1427.5,
    "glm-4.7-flash": 1422.4,
    "glm-4-7-flash": 1422.4,
    "nemotron-3-super": 1406.9,
    "gpt-oss-120b": 1389.4,
    "gpt-oss:120b": 1389.4,
    "coding-minimax-m2": 1383.3,
    "gpt-oss-20b": 1368.2,
    "gpt-oss:20b": 1368.2,
    "llama-4-scout-17b-16e-instruct": 1362.2,
    "mistral-small-3.1-24b-instruct": 1360.7,
    "llama-3.3-70b-instruct-fp8-fast": 1345.8,
    "qwen2.5-coder-32b-instruct": 1341.8,
}

LMARENA_WEBDEV_RATINGS = {
    "deepseek-v4.1-flash": 1695.5,
    "deepseek-v4.1-flash-1214": 1695.5,
    "deepseek-v4.1-flash:1214": 1695.5,
    "gemini-4-hydrogen": 1698.0,
    "coding-glm-5.4": 1693.3,
    "glm-5.4": 1693.3,
    "kimi-k3.1-pro": 1681.8,
    "kimi-k3": 1658.7,
    "deepseek-v4.1-flash-1017": 1657.0,
    "deepseek-v4.1-flash:1017": 1657.0,
    "hy4": 1651.3,
    "inkling-2-small": 1639.5,
    "mimo-v2.6-flash": 1635.5,
    "xiaomi-mimo-v2.6-flash": 1635.5,
    "mimo-v2.6-pro": 1626.9,
    "xiaomi-mimo-v2.6-pro": 1626.9,
    "coding-glm-5.3": 1619.9,
    "glm-5.3": 1619.9,
    "ernie-5.5-flash-preview": 1618.0,
    "ergo": 1613.0,
    "coding-glm-5.3-flash": 1612.1,
    "glm-5.3-flash": 1612.1,
    "coding-glm-5.2": 1608.1,
    "glm-5.2": 1608.1,
    "qwen-3.8-27b": 1590.7,
    "qwen3.8-27b": 1590.7,
    "gemini-3.8-flash": 1585.2,
    "deepseek-v4-flash": 1581.9,
    "deepseek-v4-flash-0731": 1581.9,
    "deepseek-v4-flash-0731free": 1581.9,
    "deepseek-v4-pro:0813": 1581.9,
    "deepseek-v4-pro-0813": 1581.9,
    "minimax-m3.1-flash": 1581.8,
    "mistral-large-4": 1574.5,
    "qwen4-35b-a3b": 1563.6,
    "inkling-2-mini": 1561.3,
    "gemini-3.6-flash": 1537.9,
    "muse-spark-open": 1520.1,
    "kimi-k2.6": 1508.7,
    "coding-glm-5.1": 1508.9,
    "coding-minimax-m3": 1484.4,
    "minimax-m3": 1484.4,
    "kimi-k2.7-code": 1474.6,
    "qwen3.6-plus-preview": 1462.3,
    "mimo-v2.5": 1438.3,
    "coding-glm-4.7": 1435.9,
    "gemini-3.5-flash-lite": 1435.3,
    "coding-glm-5": 1435.0,
    "nemotron-3.5-super-vl": 1408.6,
    "nemotron-3.5-super-vl-120b-a12b": 1408.6,
    "nemotron-3-5-super-vl": 1408.6,
    "coding-minimax-m2.7": 1398.7,
    "minimax-m2.7": 1398.7,
    "coding-minimax-m2.5": 1386.3,
    "coding-minimax-m2.1": 1384.1,
    "gemma-4-31b-it": 1370.8,
    "gemma4:31b": 1370.8,
    "gemma4-31b": 1370.8,
    "gemma-4-26b-a4b-it": 1356.9,
    "coding-glm-4.6": 1341.8,
    "mimo-v2-flash": 1332.6,
    "coding-minimax-m2": 1298.9,
    "gemini-3.1-flash-lite": 1256.2,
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


def _fold_key(key: str) -> str:
    folded = key.replace(".", "-").replace(":", "-")
    return CANONICAL_ALIASES.get(folded, folded)


def _folded(table: dict) -> dict:
    """Snapshot tables keep the spellings they were generated with
    (glm-4.7-flash, gpt-oss:20b, coding-glm-5.3); canonical_id folds
    dot/colon to dash and provider-spelling aliases to one key, so
    lookups fold the keys the same way. Alias keys for the other
    spelling carry identical values, so folding never collides with
    a different value — if a regenerated snapshot ever does, fail
    loudly instead of publishing one spelling's rating for another."""
    out = {}
    for key, value in table.items():
        folded = _fold_key(key)
        if folded in out and out[folded] != value:
            raise ValueError(
                f"benchmark fold collision: {key!r} -> {folded!r} "
                f"({out[folded]} != {value})")
        out[folded] = value
    return out


_RATINGS = _folded(LMARENA_RATINGS)
_ECI = _folded(EPOCH_ECI)
_CODING = _folded(LMARENA_CODING_RATINGS)
_WEBDEV = _folded(LMARENA_WEBDEV_RATINGS)


def quality_for(canonical_id: str) -> dict:
    """{tier, quality_score, quality_source, coding_rating, coding_source,
    webdev_rating, webdev_source} with honest nulls per field."""
    canonical_id = _fold_key(canonical_id)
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
