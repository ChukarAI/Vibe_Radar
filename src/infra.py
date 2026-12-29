"""Free-infra catalog for Vibe Agent (mandate 2026-12-18).

Researched snapshot 2026-12-18 (87 entries: 20 viable, 10 conditional,
57 not viable; full evidence in vibe-radar-infra-research). Viable means:
genuinely usable with no card and no KYC. Eligibility varies by
country; users must check each provider's terms for their own country.
Absence of a country clause is NOT clearance; every entry is
`verification: researched_unverified` until a real deploy proves it, and
the agent design must assume host loss. Headline truth: no free
indefinite always-on no-card host exists; composition is the pattern.

Refresh = re-research and edit this table with a new checked_at; never
upgrade `viable` without evidence.
"""

CHECKED_AT = "2026-12-18"

# rank: agent-relevance order from the research shortlist.
INFRA_CATALOG = [
    {"id": "railway", "name": "Railway Free", "category": "host", "rank": 1,
     "viable": True, "vcpu": 1, "ram_mb": 512, "storage_gb": 0.5,
     "sleep": "after 5-10 min without outbound traffic; polling/WS stays awake",
     "wake": None, "monthly_limit": "$5 usage credit",
     "card": False, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://railway.app",
     "notes": "Best long-lived fit. Unverified-account outbound limits unknown."},
    {"id": "altare", "name": "Altare", "category": "host", "rank": 2,
     "viable": None, "vcpu": 1.25, "ram_mb": 4096, "storage_gb": 15,
     "sleep": "none stated (servers do not sleep)", "wake": None,
     "monthly_limit": "Always Free: 1 server + 10 GB U3 + 1 GB KV",
     "card": False, "kyc": False, "phone": None, "commercial": None,
     "claim_url": "https://altare.gg/en/pricing",
     "notes": "Verified from own pricing/help 2026-12-19: no card, no "
              "expiry, container not VM. Conditional: US company "
              "(Relic Inc, California) with legal-eligibility clause "
              "(eligibility risk; check your country), Discord link to start from console, "
              "one trial reported a mobile-number gate; new and "
              "crowded, partial outages reported. Needs real-deploy "
              "probe before viable."},
    {"id": "freestyle", "name": "freestyle.sh", "category": "host", "rank": 3,
     "viable": True, "vcpu": 4, "ram_mb": 8192, "storage_gb": 32,
     "sleep": "pause/resume preserving RAM/process",
     "wake": "~1.7s reported", "monthly_limit": "~100 vCPU-h no-card (half of marketed 200)",
     "card": False, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://freestyle.sh",
     "notes": "Real Linux VM. No published ToS found."},
    {"id": "serv00", "name": "Serv00", "category": "host", "rank": 4,
     "viable": True, "vcpu": None, "ram_mb": 512, "storage_gb": 3,
     "sleep": None, "wake": None,
     "monthly_limit": "15 processes, 90-day login-or-delete",
     "card": False, "kyc": False, "phone": False, "commercial": False,
     "claim_url": "https://www.serv00.com",
     "notes": "SSH/cron shared hosting; ToS scope may kill agent workloads. RAM reported."},
    {"id": "netlify-server", "name": "Netlify Free + Server", "category": "host", "rank": 5,
     "viable": True, "vcpu": None, "ram_mb": 1024, "storage_gb": None,
     "sleep": "scale-to-zero after 5 min idle", "wake": None,
     "monthly_limit": "300 credits/mo (~100 h Server)",
     "card": False, "kyc": False, "phone": False, "commercial": True,
     "claim_url": "https://www.netlify.com",
     "notes": "Node + WebSockets. ToS bars embargoed-country use; check your country."},
    {"id": "cloudflare-workers-do", "name": "Cloudflare Workers + Durable Objects",
     "category": "actor", "rank": 6, "viable": True, "vcpu": None,
     "ram_mb": 128, "storage_gb": None,
     "sleep": "DO WebSocket hibernation + alarms", "wake": None,
     "monthly_limit": "100k req/day, 10 ms CPU/invocation",
     "card": False, "kyc": False, "phone": False, "commercial": True,
     "claim_url": "https://workers.cloudflare.com",
     "notes": "Waker/router/state shell, not an arbitrary process. Containers paid-only."},
    {"id": "github-codespaces", "name": "GitHub Codespaces", "category": "slice",
     "rank": 7, "viable": True, "vcpu": 2, "ram_mb": 8192, "storage_gb": None,
     "sleep": "30-min idle stop, 12 h max session", "wake": None,
     "monthly_limit": "120 core-h/mo",
     "card": False, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://github.com/features/codespaces",
     "notes": "Broadly licensed internationally. Slice executor."},
    {"id": "codesandbox", "name": "CodeSandbox", "category": "slice", "rank": 8,
     "viable": None, "vcpu": 2, "ram_mb": 1024, "storage_gb": None,
     "sleep": "hibernate/resume", "wake": "~0.5-2s",
     "monthly_limit": "400 credits/mo (~80 h Pico)",
     "card": None, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://codesandbox.io",
     "notes": "Conditional: card rule unstated on pricing page "
              "(rechecked 2026-12-29, still unstated), so no-card use "
              "is unconfirmed; viable requires stated no card + no KYC."},
    {"id": "leapcell", "name": "Leapcell", "category": "actor", "rank": 9,
     "viable": True, "vcpu": 3, "ram_mb": 4096, "storage_gb": None,
     "sleep": "serverless, no persistent process", "wake": None,
     "monthly_limit": "100k invocations + 3 GB-hours/mo, 2 GB egress",
     "card": False, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://leapcell.io", "notes": None},
    {"id": "neon", "name": "Neon", "category": "data", "rank": 10, "viable": True,
     "vcpu": None, "ram_mb": None, "storage_gb": 1,
     "sleep": "scale-to-zero 5 min", "wake": None,
     "monthly_limit": "100 projects x 100 CU-h/mo",
     "card": False, "kyc": False, "phone": False, "commercial": True,
     "claim_url": "https://neon.tech", "notes": "Postgres data layer."},
    {"id": "turso", "name": "Turso", "category": "data", "rank": 11, "viable": True,
     "vcpu": None, "ram_mb": None, "storage_gb": 5,
     "sleep": "archived after 10 days idle", "wake": None,
     "monthly_limit": "100 DBs, 500M reads/mo",
     "card": False, "kyc": False, "phone": False, "commercial": True,
     "claim_url": "https://turso.tech",
     "notes": "SQLite. Joining Supabase (Oct 2026) may change terms."},
    {"id": "upstash", "name": "Upstash", "category": "queue", "rank": 12,
     "viable": True, "vcpu": None, "ram_mb": None, "storage_gb": 0.25,
     "sleep": None, "wake": None,
     "monthly_limit": "Redis 500k cmds/mo; QStash 1k msgs/day",
     "card": False, "kyc": False, "phone": False, "commercial": True,
     "claim_url": "https://upstash.com", "notes": "QStash is the natural waker."},
    {"id": "convex", "name": "Convex", "category": "data", "rank": 13,
     "viable": True, "vcpu": None, "ram_mb": None, "storage_gb": 0.5,
     "sleep": None, "wake": None,
     "monthly_limit": "1M function calls/mo, crons included",
     "card": False, "kyc": False, "phone": False, "commercial": True,
     "claim_url": "https://www.convex.dev", "notes": None},
    {"id": "pythonanywhere", "name": "PythonAnywhere", "category": "relay",
     "rank": 14, "viable": True, "vcpu": None, "ram_mb": None,
     "storage_gb": 0.5, "sleep": "no always-on for new free accounts",
     "wake": None, "monthly_limit": "100 CPU-sec/day, monthly renewal",
     "card": False, "kyc": False, "phone": False, "commercial": False,
     "claim_url": "https://www.pythonanywhere.com",
     "notes": "Outbound allowlist only; webhook/relay at best."},
    # Conditional: one check each could move them; never build on these yet.
    {"id": "render", "name": "Render Free", "category": "host", "rank": 101,
     "viable": None, "vcpu": 0.1, "ram_mb": 512, "storage_gb": None,
     "sleep": "15 min idle", "wake": None, "monthly_limit": "750 h/mo",
     "card": False, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://render.com",
     "notes": "ToS reportedly bars some countries by name (unverified); read official terms first."},
    {"id": "vercel-hobby", "name": "Vercel Hobby", "category": "actor",
     "rank": 102, "viable": None, "vcpu": None, "ram_mb": None,
     "storage_gb": None, "sleep": "serverless", "wake": None,
     "monthly_limit": None, "card": False, "kyc": False, "phone": False,
     "commercial": False, "claim_url": "https://vercel.com",
     "notes": "Personal/non-commercial only."},
    {"id": "e2b", "name": "E2B", "category": "slice", "rank": 103,
     "viable": None, "vcpu": None, "ram_mb": None, "storage_gb": None,
     "sleep": "1 h session cap", "wake": None,
     "monthly_limit": "$100 one-time credit",
     "card": None, "kyc": False, "phone": False, "commercial": None,
     "claim_url": "https://e2b.dev",
     "notes": "Some accounts get a $5 card-verification ask; trigger unknown."},
    {"id": "appwrite", "name": "Appwrite Cloud", "category": "data",
     "rank": 104, "viable": None, "vcpu": None, "ram_mb": None,
     "storage_gb": None, "sleep": "pauses after 1 week idle", "wake": None,
     "monthly_limit": None, "card": None, "kyc": False, "phone": False,
     "commercial": None, "claim_url": "https://appwrite.io",
     "notes": "Card rule unconfirmed."},
    {"id": "alwaysdata", "name": "AlwaysData", "category": "host", "rank": 105,
     "viable": None, "vcpu": 0.25, "ram_mb": 256, "storage_gb": 1,
     "sleep": None, "wake": None, "monthly_limit": "free-for-life tier",
     "card": None, "kyc": False, "phone": False, "commercial": False,
     "claim_url": "https://www.alwaysdata.com",
     "notes": "Card evidence contradicts itself; cannot run services."},
]


# Runtime shape for the Vibe Agent on/off button (design 2026-12-18):
# one button, different adapters per host class. wake_mechanism says
# HOW a stopped host comes back, quota_kind says whether the free
# allowance resets (recurring) or is a one-time fuel tank (one_time),
# max_session_minutes caps one continuous run, and sanctions_clause
# records only that a country-eligibility clause was actually seen
# (True) or not yet checked (None) -- absence is never clearance and
# never an exclusion; users check their own country. browser_only
# hosts (wake only on a human browser visit) are deliberately absent:
# the app button cannot work on them. None = unknown / not applicable
# (data and queue entries have no host to wake).
WAKE_MECHANISMS = ("http_wake", "api_resume", "polling", "always_on",
                   "alarm")
QUOTA_KINDS = ("recurring", "one_time")

# id -> (wake_mechanism, quota_kind, max_session_minutes,
#        sanctions_clause)
_INFRA_RUNTIME = {
    "railway": ("polling", "recurring", None, None),
    "altare": ("always_on", "recurring", None, True),
    "freestyle": ("api_resume", "recurring", None, None),
    "serv00": ("always_on", "recurring", None, None),
    "netlify-server": ("http_wake", "recurring", None, True),
    "cloudflare-workers-do": ("alarm", "recurring", None, None),
    "github-codespaces": ("api_resume", "recurring", 720, None),
    "codesandbox": ("api_resume", "recurring", None, None),
    "leapcell": ("http_wake", "recurring", None, None),
    "neon": (None, "recurring", None, None),
    "turso": (None, "recurring", None, None),
    "upstash": (None, "recurring", None, None),
    "convex": (None, "recurring", None, None),
    "pythonanywhere": (None, "recurring", None, None),
    "render": ("http_wake", "recurring", None, True),
    "vercel-hobby": ("http_wake", "recurring", None, None),
    "e2b": ("api_resume", "one_time", 60, None),
    "appwrite": (None, None, None, None),
    "alwaysdata": (None, "recurring", None, None),
}


def infra_catalog() -> list[dict]:
    """Additive catalog section; researched, not live-probed (yet)."""
    out = []
    for entry in sorted(INFRA_CATALOG, key=lambda e: e["rank"]):
        wake, quota, session, sanctions = _INFRA_RUNTIME.get(
            entry["id"], (None, None, None, None))
        out.append({**entry,
                    "wake_mechanism": wake,
                    "quota_kind": quota,
                    "max_session_minutes": session,
                    "sanctions_clause": sanctions,
                    "checked_at": CHECKED_AT,
                    "verification": "researched_unverified"})
    return out
