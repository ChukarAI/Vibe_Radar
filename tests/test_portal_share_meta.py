"""Portal share metadata (30 Dec 2026, launch surface audit).

Live audit: the portal head carried only <title> + meta description --
no canonical, no Open Graph, no Twitter card -- so a shared portal
link (the 1 Jan introduction points at it) rendered as a bare URL
with no title/description card on X or chat apps. The portal URL
also appeared nowhere in the README, and the GitHub repo homepage
field was empty, so neither public surface linked to the portal.

Guards: share meta exists, og:url == canonical == the portal URL the
README links, and og/twitter title+description match the page's own
title/description so the card can never drift from the page.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = (ROOT / "docs" / "index.html").read_text()
README = (ROOT / "README.md").read_text()
PORTAL_URL = "https://chukarai.github.io/Vibe_Radar/"


def meta_content(attr, name):
    m = re.search(
        r'<meta %s="%s" content="([^"]*)">' % (attr, re.escape(name)), INDEX)
    return m.group(1) if m else None


class PortalShareMeta(unittest.TestCase):
    def test_canonical_and_og_url_are_the_portal(self):
        self.assertIn(
            '<link rel="canonical" href="%s">' % PORTAL_URL, INDEX)
        self.assertEqual(meta_content("property", "og:url"), PORTAL_URL)
        self.assertEqual(meta_content("property", "og:type"), "website")

    def test_readme_links_the_same_portal_url(self):
        self.assertIn(PORTAL_URL, README)

    def test_share_card_matches_page_title_and_description(self):
        title = re.search(r"<title>([^<]*)</title>", INDEX).group(1)
        description = meta_content("name", "description")
        self.assertTrue(title)
        self.assertTrue(description)
        for attr, prefix in (("property", "og"), ("name", "twitter")):
            self.assertEqual(
                meta_content(attr, prefix + ":title"), title)
            self.assertEqual(
                meta_content(attr, prefix + ":description"), description)

    def test_twitter_card_present_without_image_claim(self):
        # No og:image asset exists; the card must stay "summary",
        # never summary_large_image pointing at nothing.
        self.assertEqual(meta_content("name", "twitter:card"), "summary")
        self.assertNotIn("summary_large_image", INDEX)


if __name__ == "__main__":
    unittest.main()
