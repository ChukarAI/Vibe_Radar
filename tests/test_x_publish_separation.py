"""X reader/publish cookie separation (2026-12-16).

TWITTER_AUTH_TOKEN/TWITTER_CT0 are reader cookies for the X list source.
Posting must require the separate X_PUBLISH_* cookies, so configuring the
list source can never turn on tweeting from the reader account.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402

READER_ONLY = {
    "TWITTER_AUTH_TOKEN": "reader-token",
    "TWITTER_CT0": "reader-ct0",
    "X_LIST_ID": "123",
}
PUBLISH = {
    "X_PUBLISH_AUTH_TOKEN": "publish-token",
    "X_PUBLISH_CT0": "publish-ct0",
}


def _env(values):
    return mock.patch.object(config, "env", side_effect=lambda k: values.get(k, ""))


class TestXPublishSeparation(unittest.TestCase):
    def test_publish_x_ignores_reader_cookies(self):
        with _env(READER_ONLY), \
                mock.patch.object(publishers, "_post_x_async",
                                  new=mock.AsyncMock()) as post:
            publishers.publish_x([{"id": "deal"}], {})
        post.assert_not_called()

    def test_publish_x_uses_publish_cookies(self):
        with _env({**READER_ONLY, **PUBLISH}), \
                mock.patch.object(publishers, "_x_texts", return_value=["hi"]), \
                mock.patch.object(publishers, "_post_x_async",
                                  new=mock.AsyncMock()) as post:
            publishers.publish_x([{"id": "deal"}], {})
        post.assert_called_once()
        self.assertEqual(post.call_args.args[1], "publish-token")
        self.assertEqual(post.call_args.args[2], "publish-ct0")

    def test_baseline_summary_ignores_reader_cookies(self):
        with _env(READER_ONLY), \
                mock.patch.object(publishers, "_post_x_async",
                                  new=mock.AsyncMock()) as post:
            publishers.publish_baseline_summary(42, {})
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
