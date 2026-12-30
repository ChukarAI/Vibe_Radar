"""Canonical model identity across providers (Radar->Router combos).

The same underlying model appears under provider-specific ids:
``z-ai/glm-5.3:free`` (OpenRouter), ``@cf/zai-org/glm-5.3``
(Cloudflare), ``GLM-5.3`` (SambaNova), ``glm-5.3-free`` (AiHubMix),
``glm-5-3:free`` (Kenari dash-for-dot version spelling).
canonical_model_id() folds those to one key (``glm-5-3``) so the
Router can group same-name models into combos; everything else lands
in its ``others`` bucket.

Deliberately conservative: snapshot/date suffixes are KEPT
(``deepseek-v4.1-flash-1214`` != ``deepseek-v4.1-flash`` — different
builds), quant/serving suffixes are kept, and auto-router aliases
(``openrouter/free``, ``kilo-auto/free``) never fold into each other.
"""
import re

_FREE_SUFFIX_RE = re.compile(r"[:\-_ ]?\(?free\)?$")

# Provider-spelling aliases for one underlying model, in the
# dash-normalized form canonical_model_id() produces. Explicit pairs
# only, never a generic prefix/suffix rule: every entry here is a
# spelling pair the benchmark tables already score as the identical
# model (duplicate keys, identical ratings in src/benchmarks.py).
# Live 2026-12-30 these 11 split groups covered 40 of 187 catalog
# models, including both AiHubMix routes to GLM-5.3 inside one
# provider (coding-glm-5.3-free + glm-5.3-free, canonical_siblings []
# for both), so a Router fallback walk could try the same model
# twice through the same provider and key, and the portal's
# same-model line never named the other spelling's routes.
# Snapshot/date suffixes stay distinct (glm-5.3-flash-260828 is NOT
# glm-5.3-flash), and a coding- spelling with no plain counterpart
# proven (coding-glm-5.1, coding-minimax-m2.7) keeps its own key.
CANONICAL_ALIASES = {
    "coding-glm-5-3": "glm-5-3",
    "coding-glm-5-2": "glm-5-2",
    "coding-glm-5-3-flash": "glm-5-3-flash",
    "coding-glm-5-4": "glm-5-4",
    "coding-minimax-m3": "minimax-m3",
    "xiaomi-mimo-v2-6-flash": "mimo-v2-6-flash",
    "xiaomi-mimo-v2-6-pro": "mimo-v2-6-pro",
    "gemma4-31b": "gemma-4-31b-it",
    "nemotron-3-5-lightning-30b-a3b": "nemotron-3-5-lightning",
    "nemotron-3-5-super-vl-120b-a12b": "nemotron-3-5-super-vl",
    "nemotron-3-ultra-550b-a55b": "nemotron-3-ultra",
}


def is_alias_id(model_id: str) -> bool:
    """OpenRouter-style rolling alias (``~z-ai/glm-latest:free``).

    The ``~`` prefix marks a route that resolves to whatever build is
    newest upstream, not a pinned model. It stays a real, probeable
    route, but its canonical_id (``glm-latest``) matches no benchmark
    row, so it carries no tier/quality while the concrete sibling
    (``z-ai/glm-5.3:free``) does.
    """
    return isinstance(model_id, str) and model_id.startswith("~")


def canonical_model_id(model_id: str) -> str:
    s = model_id.strip().lower().lstrip("~")
    if "/" in s:
        s = s.rsplit("/", 1)[-1]
    # Strip repeatedly: double-marked ids exist live
    # (nvidia/nemotron-3.5-lightning-free:free, deepseek-flash-free:free)
    # and one pass left a "-free" canonical that split the group.
    while True:
        stripped = _FREE_SUFFIX_RE.sub("", s)
        if stripped == s:
            break
        s = stripped
    # Ollama-style size tags (gpt-oss:20b, gemma4:31b) are the same
    # model as the dashed spelling (gpt-oss-20b) elsewhere, and a
    # version dot is the same model as its dash spelling
    # (glm-4.7-flash == glm-4-7-flash, laguna-xs-2.1 == laguna-xs-2-1).
    # Folding dot->dash split 6 live canonical groups before this.
    s = s.replace("_", "-").replace(" ", "-").replace(":", "-") \
        .replace(".", "-")
    s = re.sub(r"-+", "-", s).strip("-")
    if s in ("auto", "free", "default", "latest", "chat", "fast"):
        # Generic router aliases must never fold across providers
        # (Assembly/Router bug: google/flash merged with deepseek/flash
        # class). Keep the full id as its own key.
        s = ""
    if not s:
        # Auto-router alias like "openrouter/free": the last segment was
        # the whole name. Keep the full id, normalized, as its own key.
        s = model_id.strip().lower().lstrip("~")
        s = s.replace("/", "-").replace("_", "-").replace(" ", "-") \
            .replace(":", "-").replace(".", "-")
        s = re.sub(r"-+", "-", s).strip("-")
    return CANONICAL_ALIASES.get(s, s)
