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
HTTP_TIMEOUT = 30
# Probe budget: worst case must stay well under the 30-min job timeout even
# with dozens of models (2 requests per model, sequential).
PROBE_TIMEOUT = 10
PROBE_TIME_BUDGET_SECS = 600

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"

GEMINI_MODEL_CHAIN = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
]

# Extractor fallback layers 2 and 3 (OpenAI-compatible chat endpoints).
NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_MODEL_CHAIN = [
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
]
MISTRAL_CHAT_URL = "https://api.mistral.ai/v1/chat/completions"
MISTRAL_MODEL_CHAIN = [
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
HN_LOOKBACK_HOURS = 12

REDDIT_SUBREDDITS = ["LocalLLaMA", "OpenAI"]
REDDIT_PAGE_LIMIT = 25

RSS_FEEDS = [
    ("openai", "https://openai.com/news/rss.xml"),
    ("google_ai", "https://developers.googleblog.com/feeds/posts/default"),
    ("huggingface", "https://huggingface.co/blog/feed.xml"),
    ("cloudflare", "https://blog.cloudflare.com/rss/"),
    ("together", "https://www.together.ai/blog/rss.xml"),
]

# Hostnames an extracted claim_url must match (exact or subdomain) to survive
# the prompt-injection gate. Anything else is dropped. ALLOWED_CLAIM_DOMAINS
# is the same list under the name the enrichment code uses.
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
    "novita.ai",
    "hyperbolic.xyz",
    "sambanova.ai",
    "pollinations.ai",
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
        "models": ["openai", "mistral", "llama"],
        "notes": "OpenAI-compatible, no key required. Rate limited; community funded.",
    },
]

DEAL_TYPES = ("free_tier", "credits", "promo")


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