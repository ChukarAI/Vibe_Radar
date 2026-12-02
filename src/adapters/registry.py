"""Adapter registry: every Round A source, constructed fresh per run.

Construction never touches the network and never fails; adapters whose
keys are unset simply report configured() == False and are skipped.
"""
from .offers import (
    AiHubMixAdapter,
    CerebrasAdapter,
    DahlAdapter,
    OllamaOfferAdapter,
    OrcaRouterAdapter,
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
        # Zero-spend Offers — catalog sync only, never probed
        AiHubMixAdapter(),
        OrcaRouterAdapter(),
        TokenRaAdapter(),
        CerebrasAdapter(),
        DahlAdapter(),
        SambaNovaOfferAdapter(),
        OllamaOfferAdapter(),
    ]
