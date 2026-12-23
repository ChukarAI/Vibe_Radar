"""Adapter registry: every Round A source, constructed fresh per run.

Construction never touches the network and never fails; adapters whose
keys are unset simply report configured() == False and are skipped.
"""
from .offers import (
    AiHubMixAdapter,
    BytePlusAdapter,
    CerebrasAdapter,
    DahlAdapter,
    ExperientialLabsAdapter,
    OllamaOfferAdapter,
    SambaNovaOfferAdapter,
    TokenRaAdapter,
)
from .wave1 import (
    CloudflareAdapter,
    GroqAdapter,
    KiloAdapter,
    Llm7Adapter,
    NvidiaAdapter,
    RequestyAdapter,
    TokenHarborAdapter,
    TokenRouterAdapter,
    ZaiAdapter,
)
from .wave2 import (
    AgnesAdapter,
    AirforceAdapter,
    AtriaAdapter,
    BaiPromoWatchAdapter,
    BazaarLinkAdapter,
    ClineAdapter,
    KenariAdapter,
    NaraRouterAdapter,
    NovitaAdapter,
    OrcaRouterAdapter,
    SiliconFlowAdapter,
)
from .wave3 import GeminiAdapter, SeaLionAdapter, TyphoonAdapter
from .wave4 import AimlApiAdapter, ApmixAdapter, EmperoAdapter


def build_adapters() -> list:
    return [
        # Wave 1 — live-probed, truly free
        TokenHarborAdapter(),
        RequestyAdapter(),
        TokenRouterAdapter(),
        GroqAdapter(),
        CloudflareAdapter(),
        ZaiAdapter(),
        NvidiaAdapter(),
        KiloAdapter(),
        Llm7Adapter(),
        # Wave 2 — live-probed, truly free
        NovitaAdapter(),
        BazaarLinkAdapter(),
        KenariAdapter(),
        ClineAdapter(),
        AirforceAdapter(),
        AgnesAdapter(),
        SiliconFlowAdapter(),
        NaraRouterAdapter(),
        OrcaRouterAdapter(),
        AtriaAdapter(),
        # Wave 3 — Round C: Gemini free tier as a published provider
        GeminiAdapter(),
        SeaLionAdapter(),
        TyphoonAdapter(),
        # Wave 4 — screenshot checks 2026-12-21
        EmperoAdapter(),
        AimlApiAdapter(),
        # B.AI rotating-promo watch
        BaiPromoWatchAdapter(),
        # Zero-spend Offers — catalog sync only, never probed
        AiHubMixAdapter(),
        TokenRaAdapter(),
        CerebrasAdapter(),
        DahlAdapter(),
        SambaNovaOfferAdapter(),
        OllamaOfferAdapter(),
        # Owner-key wave 2026-12-23: catalog-listed offers
        BytePlusAdapter(),
        ExperientialLabsAdapter(),
        # APMix re-probe 2026-12-23: one-time grant, credits_only
        ApmixAdapter(),
    ]
