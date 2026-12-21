"""Stated non-chat filter (2026-12-19 live audit).

17 of 202 published models were not chat models: AiHubMix 10 free rows
whose stated `types` is decision/video/image_generation/ocr, Cline 3
google/lyria music models (token price 0, per-song price upstream),
Groq 2 llama-prompt-guard + gpt-oss-safeguard classifiers, Cloudflare
llama-guard-3-8b (stated task "Text Generation"). A free marker is not
chat-ness; Router must never assign these for a chat turn.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi  # noqa: E402
from src.adapters.base import (  # noqa: E402
    ProviderSpec, non_chat_family, stated_non_chat)
from src.adapters.offers import AiHubMixAdapter  # noqa: E402
from src.adapters.openai_compat import OpenAICompatAdapter  # noqa: E402
from src.publishers import audit_catalog  # noqa: E402


class StatedNonChat(unittest.TestCase):
    def test_aihubmix_types(self):
        for types in ("decision", "video", "image_generation", "ocr",
                      "embedding", "tts", "rerank", "stt", "moderation"):
            self.assertTrue(stated_non_chat({"types": types}), types)
        self.assertFalse(stated_non_chat({"types": "llm"}))
        # Mixed stated types that include llm still answer chat.
        self.assertFalse(stated_non_chat({"types": "image_generation,llm"}))
        self.assertFalse(stated_non_chat({"types": "llm,search"}))
        self.assertFalse(stated_non_chat({}))
        self.assertFalse(stated_non_chat({"types": ""}))

    def test_output_modalities_without_text(self):
        self.assertTrue(stated_non_chat(
            {"architecture": {"output_modalities": ["image"]}}))
        self.assertTrue(stated_non_chat({"output_modalities": "video"}))
        self.assertTrue(stated_non_chat(
            {"modalities": {"input": ["text"], "output": ["json"]}}))
        # Text output (even with audio/image) still answers a chat turn.
        self.assertFalse(stated_non_chat(
            {"architecture": {"output_modalities": ["text", "audio"]}}))
        self.assertFalse(stated_non_chat(
            {"architecture": {"output_modalities": ["text"]}}))
        self.assertFalse(stated_non_chat(
            {"architecture": {"input_modalities": ["image"]}}))

    def test_family_markers(self):
        for mid in ("meta-llama/llama-prompt-guard-2-22m",
                    "openai/gpt-oss-safeguard-20b",
                    "@cf/meta/llama-guard-3-8b",
                    "google/lyria-4", "google/lyria-3-clip-preview",
                    "nvidia/llama-3.1-nemoguard-8b-topic-control",
                    "nvidia/llama-3.1-nemotron-safety-guard-8b-v3",
                    "nvidia/nemotron-3.5-decision-8b",
                    "perplexity-ai/pplx-decider-v1.3"):
            self.assertTrue(non_chat_family(mid), mid)
        for mid in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b",
                    "google/gemma-4-31b-it:free", ""):
            self.assertFalse(non_chat_family(mid), mid)


def _adapter(rows):
    spec = ProviderSpec(
        provider_id="cline", name="Cline",
        base_url="https://example.invalid/v1",
        claim_url="https://example.invalid", key_env="X_API_KEY")
    adapter = OpenAICompatAdapter(
        spec, "https://example.invalid/models",
        "https://example.invalid/chat",
        lambda raw: True)
    adapter.fetch_models_payload = lambda: rows
    return adapter


class DiscoverDropsNonChat(unittest.TestCase):
    def test_openai_compat_discover(self):
        rows = [
            {"id": "google/lyria-4",
             "architecture": {"output_modalities": ["text", "audio"]}},
            {"id": "meta-llama/llama-prompt-guard-2-86m"},
            {"id": "img-only",
             "architecture": {"output_modalities": ["image"]}},
            {"id": "z-ai/glm-5.3:free",
             "architecture": {"output_modalities": ["text"]}},
            {"id": "plain-chat"},
        ]
        found = [m["id"] for m in _adapter(rows).discover()]
        self.assertEqual(found, ["z-ai/glm-5.3:free", "plain-chat"])

    def test_aihubmix_discover(self):
        rows = [
            {"model_id": "happywan", "types": "video",
             "pricing": {"input": 0, "output": 0}},
            {"model_id": "jina-ocr-v1", "types": "ocr",
             "pricing": {"input": 0, "output": 0}},
            {"model_id": "decision-model-preview", "types": "decision",
             "pricing": {"input": 0, "output": 0}},
            {"model_id": "glm-5.3-free", "types": "llm",
             "pricing": {"input": 0, "output": 0}},
            {"model_id": "paid-llm", "types": "llm",
             "pricing": {"input": 1, "output": 2}},
        ]
        adapter = AiHubMixAdapter()
        with mock.patch.object(adapter, "get_json",
                               return_value=(200, rows)):
            found = [m["id"] for m in adapter.discover()]
        self.assertEqual(found, ["glm-5.3-free"])


class PruneAndAudit(unittest.TestCase):
    def test_prune_published_family_models(self):
        entry = {"provider_id": "groq", "models": [
            {"id": "meta-llama/llama-prompt-guard-2-22m"},
            {"id": "openai/gpt-oss-safeguard-20b"},
            {"id": "openai/gpt-oss-120b"},
        ]}
        multi._prune_non_chat_family(entry, "groq")
        self.assertEqual([m["id"] for m in entry["models"]],
                         ["openai/gpt-oss-120b"])

    def test_audit_rejects_family_model(self):
        out = {"provider_models": [], "daily_free_chain": [],
               "keyless_endpoints": [],
               "providers_catalog": [{"provider_id": "groq", "models": [
                   {"id": "meta-llama/llama-prompt-guard-2-22m",
                    "canonical_id": "llama-prompt-guard-2-22m",
                    "free": True, "price_micros": 0,
                    "context_length": 512}]}]}
        problems = audit_catalog(out)
        self.assertTrue(any("non-chat family" in p for p in problems),
                        problems)


if __name__ == "__main__":
    unittest.main()
