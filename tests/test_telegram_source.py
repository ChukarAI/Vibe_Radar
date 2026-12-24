"""Telegram source tests: t.me/s/<channel> preview pages as a Radar source.

No login, no credentials — the parser works on the public preview HTML.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, sources  # noqa: E402

FIXTURE = """
<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="AISaaSDealsPulse/293" data-view="x">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text" dir="auto">🔥 [Low-Cost AI API] Qwen: Qwen4 35B A3B<br>Free tier, no card</div>
    <div class="tgme_widget_message_footer"><span class="tgme_widget_message_date"><time datetime="2026-12-10T13:00:09+00:00">Dec 10</time></span></div>
  </div>
</div></div>
<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="AISaaSDealsPulse/294" data-view="y">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text" dir="auto">DeepSeek-V4.1-Flash is out, cheaper API pricing</div>
    <div class="tgme_widget_message_footer"><span class="tgme_widget_message_date"><time datetime="2026-12-11T08:00:00+00:00">Dec 11</time></span></div>
  </div>
</div></div>
<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="AISaaSDealsPulse/295" data-view="z">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_photo_wrap"></div>
  </div>
</div></div>
<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="otherchannel/1" data-view="w">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text" dir="auto">Not our channel</div>
  </div>
</div></div>
"""


class _Resp:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


class TestTelegramSource(unittest.TestCase):
    def test_config_channels(self):
        self.assertEqual(config.TELEGRAM_CHANNELS,
                         ["AISaaSDealsPulse", "deepseek_ai", "bynara_ai",
                          "AiwithISRA", "Runcomputer", "kenari_updates",
                          "apmix_ai", "ineedofc"])

    def test_parse_page(self):
        items = sources._parse_telegram_page(FIXTURE, "AISaaSDealsPulse")
        # 295 has no text (skipped); otherchannel/1 is not ours (skipped)
        self.assertEqual(len(items), 2)
        first, second = items
        self.assertEqual(first["id"], "tg:AISaaSDealsPulse:293")
        self.assertEqual(first["source"], "telegram:AISaaSDealsPulse")
        self.assertEqual(first["url"], "https://t.me/AISaaSDealsPulse/293")
        self.assertIn("Qwen4 35B A3B", first["text"])
        self.assertNotIn("<br>", first["text"])
        self.assertEqual(first["ts"], 1796907609)  # 2026-12-10T13:00:09Z
        self.assertEqual(second["id"], "tg:AISaaSDealsPulse:294")
        self.assertIn("DeepSeek-V4.1-Flash", second["text"])

    def test_parse_page_channel_case_insensitive(self):
        # data-post carries the canonical username case ("Runcomputer");
        # a config entry in another case must still parse (2026-12-16:
        # lowercase "runcomputer" silently yielded zero posts).
        items = sources._parse_telegram_page(FIXTURE, "aisaasdealspulse")
        self.assertEqual(len(items), 2)

    def test_fetch_non_200_skips(self):
        with mock.patch.object(sources, "_get", return_value=_Resp(404)):
            self.assertEqual(sources.fetch_telegram_posts(), [])

    def test_fetch_exception_skips(self):
        with mock.patch.object(
                sources, "_get",
                side_effect=requests.RequestException("boom")):
            self.assertEqual(sources.fetch_telegram_posts(), [])

    def test_fetch_parses_live_shape(self):
        with mock.patch.object(sources, "_get", return_value=_Resp(200, FIXTURE)):
            with mock.patch.object(config, "TELEGRAM_CHANNELS",
                                   ["AISaaSDealsPulse"]):
                items = sources.fetch_telegram_posts()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["id"], "tg:AISaaSDealsPulse:293")

    def test_collect_posts_includes_telegram(self):
        hn = [{"id": "hn:1", "source": "hackernews", "title": "t", "url": "u",
               "text": "x", "ts": 1}]
        tg = [{"id": "tg:AISaaSDealsPulse:1", "source": "telegram:AISaaSDealsPulse",
               "title": "t", "url": "u", "text": "x", "ts": 2}]
        with mock.patch.object(sources, "fetch_hn_posts", return_value=hn), \
             mock.patch.object(sources, "fetch_rss_posts", return_value=[]), \
             mock.patch.object(sources, "fetch_reddit_posts", return_value=[]), \
             mock.patch.object(sources, "fetch_x_list_posts", return_value=[]), \
             mock.patch.object(sources, "fetch_telegram_posts", return_value=tg):
            posts = sources.collect_posts()
        self.assertEqual({p["id"] for p in posts},
                         {"hn:1", "tg:AISaaSDealsPulse:1"})


if __name__ == "__main__":
    unittest.main()
