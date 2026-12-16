"""Regression tests for the 2026-12-16 audit fixes (5 approved fixes)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, extractor, sources  # noqa: E402

TG_HREF_FIXTURE = """
<div class="tgme_widget_message js-widget_message" data-post="bynara_ai/42">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text" dir="auto">Free models are back! <a href="https://bynara.id/pricing" target="_blank">claim here</a> or see <a href="https://t.me/bynara_ai/40">previous post</a> and <a href="https://bynara.id/pricing">again</a></div>
    <div class="tgme_widget_message_footer"><time datetime="2026-12-16T10:00:00+00:00">Dec 16</time></div>
  </div>
</div>
"""


class TestTelegramHrefs(unittest.TestCase):
    def test_href_urls_appended_to_text(self):
        items = sources._parse_telegram_page(TG_HREF_FIXTURE, "bynara_ai")
        self.assertEqual(len(items), 1)
        # Provider URL survives exactly once; t.me self-link excluded.
        self.assertEqual(items[0]["text"].count("https://bynara.id/pricing"), 1)
        self.assertNotIn("https://t.me/bynara_ai/40", items[0]["text"])


class TestAllowlistProviderDomains(unittest.TestCase):
    def test_own_provider_domains_allowed(self):
        for url in (
            "https://bynara.id/pricing",
            "https://router.bynara.id/v1",
            "https://runcomputer.id",
            "https://tokenharbor.ai",
            "https://requesty.ai",
            "https://kilo.ai",
            "https://llm7.io",
            "https://z.ai",
            "https://api.siliconflow.com/v1",
            "https://bazaarlink.ai",
            "https://cline.bot",
            "https://api.airforce",
            "https://agnes-ai.com",
            "https://api.atria-asi.ai/docs",
            "https://b.ai",
            "https://tokenrouter.com",
            "https://aihubmix.com",
            "https://orcarouter.ai",
            "https://tokenra.io",
            "https://inference.dahl.global",
            "https://build.nvidia.com",
            "https://ollama.com",
        ):
            self.assertTrue(extractor.domain_allowed(url), url)

    def test_unrelated_domain_still_dropped(self):
        self.assertFalse(extractor.domain_allowed("https://evil.example.com/free"))
        self.assertFalse(extractor.domain_allowed("https://notbynara.id.evil.com/"))


if __name__ == "__main__":
    unittest.main()
