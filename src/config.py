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

ENTITY_COOLDOWN_DAYS = 7
POST_RETENTION_DAYS = 30
MAX_STRIKES = 3
REVERIFY_INTERVAL_SECS = 43200  # 12h: skip re-probing fresher catalog entries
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
# the prompt-injection gate. Anything else is dropped.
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