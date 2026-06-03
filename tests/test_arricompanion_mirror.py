import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arricompanion_mirror import extract_book_links, strip_archive_noise
from arricompanion_mirror import _rewrite_html_links
from arricompanion_mirror import mirror_one_page


class MirrorHelpersTest(unittest.TestCase):
    def test_extract_book_links_keeps_only_in_scope_html(self):
        html = """
        <a href="ch03.html#id591995">Dynamic Range</a>
        <a href="https://web.archive.org/web/20240618222504/http://dicomp.arri.de/digital/digital_systems/DIcompanion/ch04.html">Next</a>
        <a href="https://example.com/outside.html">Outside</a>
        """

        links = extract_book_links(
            html,
            "https://web.archive.org/web/20240618222504/http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html",
        )

        self.assertEqual(links, ["ch03.html#id591995", "ch04.html"])

    def test_strip_archive_noise_removes_toolbar_and_extensions(self):
        html = (
            '<link rel="stylesheet" href="https://web-static.archive.org/_static/css/banner-styles.css?v=1" />'
            '<div id="wm-ipp">bar</div><iframe src="chrome-extension://abc/thing"></iframe><p>keep</p>'
        )
        cleaned = strip_archive_noise(html)

        self.assertNotIn("wm-ipp", cleaned)
        self.assertNotIn("chrome-extension://", cleaned)
        self.assertNotIn("web-static.archive.org", cleaned)
        self.assertIn("<p>keep</p>", cleaned)

    def test_rewrite_html_links_handles_relative_wayback_resource_urls(self):
        html = '<link rel="stylesheet" href="/web/20231210230511cs_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/booksidebar.css" type="text/css"/>'
        rewritten = _rewrite_html_links(
            html,
            "https://web.archive.org/web/20231210230511/http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html",
            Path("/tmp"),
        )

        self.assertIn('href="booksidebar.css"', rewritten)


class DownloaderTest(unittest.TestCase):
    def test_mirror_one_page_writes_clean_html(self):
        class _Headers:
            def get_content_type(self):
                return "text/html"

        class _Response:
            def __init__(self, body: bytes):
                self._body = body
                self.headers = _Headers()

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return self._body

            def geturl(self):
                return "https://web.archive.org/web/20240618222504/http://dicomp.arri.de/digital/digital_systems/DIcompanion/ch03.html"

        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "out.html"
            body = b'<!doctype html><html><body><div id="wm-ipp">bar</div><h1>Chapter 3. Scanning</h1></body></html>'
            with patch("arricompanion_mirror.urlopen", return_value=_Response(body)):
                mirror_one_page("https://web.archive.org/web/20240618222504/http://dicomp.arri.de/digital/digital_systems/DIcompanion/ch03.html", out)
            self.assertTrue(out.exists())
            text = out.read_text(encoding="utf-8")
            self.assertIn("Chapter 3. Scanning", text)
            self.assertNotIn("wm-ipp", text)
