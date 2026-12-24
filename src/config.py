"""Shared configuration for the Vibe Radar pipeline."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"
STATE_DIR = ROOT / "state"
CATALOG_PATH = DOCS_DIR / "catalog.json"
FEED_PATH = DOCS_DIR / "feed.json"
SEEN_PATH = STATE_DIR / "seen.json"
AFFILIATES_PATH = ROOT / "affiliates.json"

USER_AGENT = "VibeRadar/1.0 (+https://github.com/ChukarAI/Vibe_Radar; free-tier discovery bot)"
# Some provider edges (Groq, Ollama) sit behind Cloudflare bot rules that
# reject Python's default User-Agent from GitHub Actions IPs (error 1010).
# Adapters for those edges MUST send this browser-like UA instead.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HTTP_TIMEOUT = 30
# Probe budget: worst case must stay well under the 30-min job timeout even
# with dozens of models (2 requests per model, sequential).
PROBE_TIMEOUT = 10
PROBE_TIME_BUDGET_SECS = 600

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
# Docs-verified 2026-12-18: :free models 20 RPM / 50 RPD (1,000 RPD after
# $10 lifetime credits). Stated on every OpenRouter catalog entry.
OPENROUTER_FREE_LIMITS = {
    "limit_basis": "requests", "rpm": 20, "rpd": 50,
    "reset_window": "daily 00:00 UTC", "limit_source": "docs",
}
# Same docs (re-verified 2026-12-22): the Free plan needs no card and
# :free models need no credit purchase; buying credits is optional and
# only raises the daily cap (50 -> 1,000 RPD). Stated on every
# OpenRouter entry/deal so no-card/no-deposit filters (portal
# requires_card === false) do not drop the flagship truly_free
# provider for an unpublished null.
OPENROUTER_FREE_BILLING = {
    "offer_type": "free_tier", "requires_card": False,
    "requires_deposit": False,
}
# Pollinations Classic anonymous tier (docs 2026-12-18).
POLLINATIONS_ANON_LIMITS = {
    "limit_basis": "requests", "rpd": 100, "concurrency": 1,
    "reset_window": "daily 00:00 UTC", "limit_source": "docs",
}
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"

# Benchmark-aligned extractor chains (Round B, hallucination & quality
# benchmarks): Gemini 4-hydrogen first; Super VL before Lightning;
# Mistral Large 4 first, Small 4 as fallback.
GEMINI_MODEL_CHAIN = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

# Extractor fallback layers 2 and 3 (OpenAI-compatible chat endpoints).
NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_MODEL_CHAIN = [
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
]
MISTRAL_CHAT_URL = "https://api.mistral.ai/v1/chat/completions"
MISTRAL_MODEL_CHAIN = [
    "mistral-large-latest",
    "mistral-small-latest",
]

ENTITY_COOLDOWN_DAYS = 7
POST_RETENTION_DAYS = 30
MAX_STRIKES = 3
# 24h: comfortably under OpenRouter's 50 req/day free-account cap even
# when the whole catalog is re-probed inside one day.
REVERIFY_INTERVAL_SECS = 86400

# Link enrichment (extractor): bounded, allowlisted page fetches so the
# LLM reads real pricing/limit details instead of guessing.
ENRICH_TIMEOUT = 8
ENRICH_MAX_BYTES = 20480
ENRICH_TEXT_CHARS = 3500
MAX_SOCIAL_CHARS = 240
X_DIGEST_THRESHOLD = 2
LLM_BATCH_SIZE = 8
MAX_POSTS_PER_RUN = 40

HN_QUERIES = ["free API credits", "free tier", "API promo", "free LLM API"]
HN_LOOKBACK_HOURS = 48

REDDIT_SUBREDDITS = ["LocalLLaMA", "OpenAI"]
REDDIT_PAGE_LIMIT = 25

RSS_FEEDS = [
    ("openai", "https://openai.com/news/rss.xml"),
    ("google_ai", "https://developers.googleblog.com/feeds/posts/default"),
    ("huggingface", "https://huggingface.co/blog/feed.xml"),
    ("cloudflare", "https://blog.cloudflare.com/rss/"),
    ("together", "https://www.together.ai/blog/rss.xml"),
]

# Telegram channels read as a SOURCE (public t.me/s/<channel> preview pages:
# no login, no credentials, no card). Mohmmad-approved 2026-12-11.
# AISaaSDealsPulse posts free/cheap API deals and free tiers (incl. OpenRouter);
# deepseek_ai is DeepSeek's official channel (new models, API price changes).
# Rejected the same day: @aipost (general AI news, not deals) and
# @best_ai_tools (mostly ads). Add Mohmmad's own channels here when he sends them.
TELEGRAM_CHANNELS = ["AISaaSDealsPulse", "deepseek_ai", "bynara_ai", "AiwithISRA",
                     "Runcomputer", "kenari_updates", "apmix_ai", "ineedofc"]

# Hostnames an extracted claim_url must match (exact or subdomain) to survive
# the prompt-injection gate. Anything else is dropped. ALLOWED_CLAIM_DOMAINS
# is the same list under the name the enrichment code uses.
# NOTE: when adding a provider adapter, add its claim/base domain here too —
# otherwise extracted deals for that provider are silently dropped at the
# gate and enrichment never fetches its pages (2026-12-16 audit finding).
DOMAIN_ALLOWLIST = [
    "openrouter.ai",
    "ai.google.dev",
    "aistudio.google.com",
    "cloud.google.com",
    "developers.googleblog.com",
    "openai.com",
    "anthropic.com",
    "mistral.ai",
    "groq.com",
    "together.ai",
    "fireworks.ai",
    "cohere.com",
    "deepseek.com",
    "x.ai",
    "cerebras.ai",
    "cloudflare.com",
    "huggingface.co",
    "siliconflow.cn",
    "siliconflow.com",
    "novita.ai",
    "hyperbolic.xyz",
    "sambanova.ai",
    "pollinations.ai",
    "nvidia.com",
    "ollama.com",
    # Radar's own gateway/provider domains (from adapter claim/base URLs).
    "bynara.id",
    "runcomputer.id",
    "tokenharbor.ai",
    "requesty.ai",
    "kilo.ai",
    "llm7.io",
    "z.ai",
    "alibaba.com",
    "qwen.ai",
    "moonshot.ai",
    "minimax.io",
    "bazaarlink.ai",
    "kenari.id",
    "sea-lion.ai",
    "opentyphoon.ai",
    "cline.bot",
    "api.airforce",
    "agnes-ai.com",
    "atria-asi.ai",
    "b.ai",
    "tokenrouter.com",
    "aihubmix.com",
    "orcarouter.ai",
    "empero.org",
    "aimlapi.com",
    "tokenra.io",
    "dahl.global",
    "byteplus.com",
    "bytepluses.com",
    "experientiallabs.ai",
    "apmix.ai",
    "github.com",
    "reddit.com",
    "news.ycombinator.com",
    "x.com",
    "twitter.com",
]
ALLOWED_CLAIM_DOMAINS = DOMAIN_ALLOWLIST

# Aggregator/social hosts are valid claim targets in posts but useless (and
# noisy) as enrichment fetches: their pages are link lists, not offer pages.
ENRICH_SKIP_HOSTS = {
    "news.ycombinator.com",
    "reddit.com",
    "www.reddit.com",
    "old.reddit.com",
    "x.com",
    "twitter.com",
}

# Curated keyless (no API key) endpoints surfaced for Vibe Router.
KEYLESS_ENDPOINTS = [
    {
        "name": "Pollinations Text",
        "base_url": "https://text.pollinations.ai/openai",
        "check_url": "https://text.pollinations.ai/models",
        "models": ["openai-fast"],  # refreshed from check_url + chat-probed each sweep
        "notes": "OpenAI-compatible, no key required. Rate limited; community funded.",
    },
]

DEAL_TYPES = ("free_tier", "credits", "promo")

# ---------------------------------------------------------------------------
# Round A: multi-provider adapters, trust tiers, identity check.
# ---------------------------------------------------------------------------

# Per-provider probe governance: a provider's first discovery is a silent
# baseline (snapshot -> pending queue); at most this many NEW models are
# live-probed per provider per sweep so big catalogs can never blow the
# probe time budget or a daily free quota.
MAX_NEW_PROBES_PER_PROVIDER = 6
# Identity Check Phase 2 is deliberately rare: onboarding + weekly, and
# never more than this many models across ALL gateways in one run.
MAX_IDENTITY_CHECKS_PER_RUN = 3
IDENTITY_RECHECK_SECS = 7 * 86400
# Large catalogs (NVIDIA NIM) re-verify on a slower cadence.
REVERIFY_INTERVAL_LARGE_SECS = 259200  # 72h

# Trust tiers (Mohmmad, approved 2026-12-02): A = proven first-party /
# established, B = proving, C = unproven / suspect. Tier is a property of
# the SOURCE; the portal sorts tier-first.
TRUST_TIERS = {
    "openrouter": "A",
    "groq": "A",
    "cloudflare": "A",
    "zai": "A",
    "nvidia": "A",
    "cerebras": "A",
    "sambanova": "A",
    "ollama": "A",
    "tokenharbor": "B",
    "requesty": "B",
    "kilo": "B",
    "llm7": "B",
    "pollinations": "B",
    "aihubmix": "B",
    "orcarouter": "B",
    "tokenra": "B",
    "dahl": "B",
    "tokenrouter": "C",
    # Wave 2 (Mohmmad-approved, Round B)
    "novita": "A",
    "cline": "A",
    "siliconflow": "A",
    "bazaarlink": "B",
    "airforce": "B",
    "agnes": "B",
    "nararouter": "B",
    "atria": "B",
    "bai": "B",
    "kenari": "B",
    "sealion": "A",
    "typhoon": "A",
    # Wave 3 (Mohmmad-approved, Round C)
    "gemini": "A",
    # Wave 4 (screenshot checks 2026-12-21): gateways, proving
    "empero": "B",
    "aimlapi": "B",
    # Owner-key wave 2026-12-23
    "byteplus": "A",
    "experientiallabs": "B",
    "apmix": "B",
}

# Additive category on catalog/directory/feed items. The first category is
# llm_api; future categories (compute_vps, database, ...) slot in without
# schema breaks.
CATEGORY_LLM_API = "llm_api"

# Access sections (Mohmmad's 4-section portal layout; "not_viable" sources
# are never wired, so only three sections exist in the catalog).
ACCESS_SECTIONS = ("truly_free", "card_or_deposit", "credits_only")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def parse_api_keys(raw: str | None) -> list[str]:
    """Split a possibly comma-separated secret into individual keys.

    Backward-compatible: a single key with no commas yields a one-item
    list; empty/None input yields an empty list. Whitespace around keys
    is stripped and empty segments are dropped.
    """
    if not raw:
        return []
    return [part.strip() for part in str(raw).split(",") if part.strip()]