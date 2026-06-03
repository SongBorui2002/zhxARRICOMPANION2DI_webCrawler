import sys
import unittest
import re
import tempfile
import threading
from pathlib import Path
from urllib.error import URLError


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arricompanion_mirror import (
    FetchResult,
    _candidate_fallbacks,
    _canonical_local_key,
    classify_targets,
    fetch_with_fallback,
    main,
    mirror_site,
)


class DownloaderBehaviorTest(unittest.TestCase):
    def test_classify_targets_splits_pages_and_assets(self):
        links = [
            "ch04.html",
            "doubleexposure.html",
            "proxy/doubleexposure.jpg",
            "booksidebar.css",
            "proxy/scene2digital_log.png",
        ]

        pages, assets = classify_targets(links)

        self.assertEqual(pages, ["ch04.html", "doubleexposure.html"])
        self.assertEqual(assets, ["proxy/doubleexposure.jpg", "booksidebar.css", "proxy/scene2digital_log.png"])

    def test_main_help_returns_zero(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_fetch_with_fallback_uses_archive_after_origin_timeout(self):
        calls: list[str] = []

        def fetcher(url: str) -> FetchResult:
            calls.append(url)
            if url.startswith("http://dicomp.arri.de/"):
                raise TimeoutError("origin timeout")
            return FetchResult(url=url, body=b"<html>ok</html>", content_type="text/html")

        result = fetch_with_fallback(
            "http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html",
            fetcher=fetcher,
        )

        self.assertEqual(result.body, b"<html>ok</html>")
        self.assertGreaterEqual(len(calls), 2)
        self.assertTrue(any(url.startswith("https://web.archive.org/web/") for url in calls[1:]))

    def test_fetch_with_fallback_can_drop_from_https_archive_to_http_archive(self):
        calls: list[str] = []

        def fetcher(url: str) -> FetchResult:
            calls.append(url)
            if url.startswith("http://dicomp.arri.de/"):
                raise TimeoutError("origin timeout")
            if url.startswith("https://web.archive.org/"):
                raise URLError("ssl eof")
            return FetchResult(url=url, body=b"<html>ok</html>", content_type="text/html")

        result = fetch_with_fallback(
            "http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html",
            fetcher=fetcher,
        )

        self.assertEqual(result.body, b"<html>ok</html>")
        self.assertTrue(any(url.startswith("http://web.archive.org/web/") for url in calls))

    def test_candidate_fallbacks_use_image_replay_for_images(self):
        candidates = _candidate_fallbacks(
            "http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/doubleexposure.jpg"
        )

        self.assertIn(
            "https://web.archive.org/web/20240618222504im_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/doubleexposure.jpg",
            candidates,
        )
        self.assertIn(
            "http://web.archive.org/web/20240618222504im_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/doubleexposure.jpg",
            candidates,
        )

    def test_candidate_fallbacks_use_css_replay_for_stylesheets(self):
        candidates = _candidate_fallbacks(
            "http://dicomp.arri.de/digital/digital_systems/DIcompanion/booksidebar.css"
        )

        self.assertIn(
            "https://web.archive.org/web/20240618222504cs_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/booksidebar.css",
            candidates,
        )
        self.assertIn(
            "http://web.archive.org/web/20240618222504cs_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/booksidebar.css",
            candidates,
        )

    def test_canonical_local_key_normalizes_relative_origin_and_wayback_forms(self):
        self.assertEqual(_canonical_local_key("proxy/alias.jpg"), "proxy/alias.jpg")
        self.assertEqual(
            _canonical_local_key(
                "http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/alias.jpg"
            ),
            "proxy/alias.jpg",
        )
        self.assertEqual(
            _canonical_local_key(
                "https://web.archive.org/web/20240618222504im_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/alias.jpg"
            ),
            "proxy/alias.jpg",
        )

    def test_fetch_with_fallback_rejects_wayback_html_for_image_and_keeps_trying(self):
        calls: list[str] = []

        def fetcher(url: str) -> FetchResult:
            calls.append(url)
            if url == "http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/chart.png":
                raise TimeoutError("origin timeout")
            if url.startswith("https://web.archive.org/web/20240618222504im_/"):
                return FetchResult(url=url, body=b"<!DOCTYPE html><title>Wayback Machine</title>", content_type="text/html")
            if url.startswith("http://web.archive.org/web/20240618222504im_/"):
                return FetchResult(url=url, body=b"\x89PNG\r\n\x1a\n", content_type="image/png")
            raise TimeoutError(f"unexpected {url}")

        result = fetch_with_fallback(
            "http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/chart.png",
            fetcher=fetcher,
        )

        self.assertEqual(result.body, b"\x89PNG\r\n\x1a\n")
        self.assertTrue(any("20240618222504im_" in url for url in calls))
        self.assertEqual(calls[1], "https://web.archive.org/web/20240618222504im_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/chart.png")
        self.assertEqual(calls[2], "http://web.archive.org/web/20240618222504im_/http://dicomp.arri.de/digital/digital_systems/DIcompanion/proxy/chart.png")

    def test_mirror_site_crawls_pages_assets_and_uses_workers(self):
        seed_url = "https://web.archive.org/web/20240618222504/http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html"
        origin = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
        pages = {
            origin + "index.html": (
                '<html><head><link rel="stylesheet" href="booksidebar.css"></head>'
                '<body><a href="ch03.html#id591995">Dynamic Range</a>'
                '<a href="https://web.archive.org/web/20240618222504/http://dicomp.arri.de/digital/digital_systems/DIcompanion/doubleexposure.html">Next</a>'
                '<img src="proxy/cover.jpg"></body></html>'
            ),
            origin + "ch03.html": '<html><body><a href="proxy/chart.png">chart</a></body></html>',
            origin + "doubleexposure.html": "<html><body>figure</body></html>",
        }
        assets = {
            origin + "booksidebar.css": 'body{background:url("proxy/bg.png")}',
            origin + "proxy/cover.jpg": b"COVER",
            origin + "proxy/chart.png": b"CHART",
            origin + "proxy/bg.png": b"BG",
        }
        thread_names: list[str] = []
        lock = threading.Lock()

        def fetcher(url: str) -> FetchResult:
            with lock:
                thread_names.append(threading.current_thread().name)
            resolved = re.sub(r"^https://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", url)
            resolved = re.sub(r"#.*$", "", resolved)
            if resolved in pages:
                return FetchResult(url=resolved, body=pages[resolved].encode("utf-8"), content_type="text/html")
            if resolved in assets:
                body = assets[resolved]
                content_type = "text/css" if resolved.endswith(".css") else "application/octet-stream"
                if isinstance(body, str):
                    body = body.encode("utf-8")
                return FetchResult(url=resolved, body=body, content_type=content_type)
            raise FileNotFoundError(resolved)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "DIcompanion"
            mirror_site(seed_url, out_dir, max_workers=4, fetcher=fetcher)

            self.assertTrue((out_dir / "index.html").exists())
            self.assertTrue((out_dir / "ch03.html").exists())
            self.assertTrue((out_dir / "doubleexposure.html").exists())
            self.assertTrue((out_dir / "booksidebar.css").exists())
            self.assertTrue((out_dir / "proxy" / "cover.jpg").exists())
            self.assertTrue((out_dir / "proxy" / "chart.png").exists())
            self.assertTrue((out_dir / "proxy" / "bg.png").exists())

            index = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="booksidebar.css"', index)
            self.assertIn('href="ch03.html#id591995"', index)
            self.assertIn('href="doubleexposure.html"', index)
            self.assertIn('src="proxy/cover.jpg"', index)

            css = (out_dir / "booksidebar.css").read_text(encoding="utf-8")
            self.assertIn('url("proxy/bg.png")', css)

            self.assertTrue(any(name != "MainThread" for name in thread_names))

    def test_mirror_site_single_page_downloads_direct_and_css_resources(self):
        seed_url = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/ch03.html"
        origin = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
        pages = {
            origin + "ch03.html": (
                '<html><head><link rel="stylesheet" href="booksidebar.css"></head>'
                '<body><img src="proxy/chart.png"><p>Scanning</p></body></html>'
            ),
        }
        assets = {
            origin + "booksidebar.css": b'body{background:url("proxy/bg.png")}',
            origin + "proxy/chart.png": b"CHART",
            origin + "proxy/bg.png": b"BG",
        }

        def fetcher(url: str) -> FetchResult:
            resolved = re.sub(r"^https://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", url)
            resolved = re.sub(r"^http://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", resolved)
            resolved = re.sub(r"#.*$", "", resolved)
            if resolved in pages:
                return FetchResult(url=resolved, body=pages[resolved].encode("utf-8"), content_type="text/html")
            if resolved in assets:
                body = assets[resolved]
                content_type = "text/css" if resolved.endswith(".css") else "application/octet-stream"
                return FetchResult(url=resolved, body=body, content_type=content_type)
            raise TimeoutError(f"missing {resolved}")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "DIcompanion"
            mirror_site(seed_url, out_dir, max_workers=2, fetcher=fetcher)

            self.assertTrue((out_dir / "ch03.html").exists())
            self.assertTrue((out_dir / "booksidebar.css").exists())
            self.assertTrue((out_dir / "proxy" / "chart.png").exists())
            self.assertTrue((out_dir / "proxy" / "bg.png").exists())

            html = (out_dir / "ch03.html").read_text(encoding="utf-8")
            self.assertIn('href="booksidebar.css"', html)
            self.assertIn('src="proxy/chart.png"', html)

            css = (out_dir / "booksidebar.css").read_text(encoding="utf-8")
            self.assertIn('url("proxy/bg.png")', css)

    def test_mirror_site_records_missing_assets_and_keeps_pages(self):
        seed_url = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html"
        origin = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
        pages = {
            origin + "index.html": (
                '<html><head><link rel="stylesheet" href="booksidebar.css"></head>'
                '<body><a href="ch03.html">Chapter</a>'
                '<img src="proxy/cover.jpg"></body></html>'
            ),
            origin + "ch03.html": "<html><body>ok</body></html>",
        }
        assets = {
            origin + "booksidebar.css": 'body{background:url("proxy/bg.png")}',
        }

        def fetcher(url: str) -> FetchResult:
            resolved = re.sub(r"^https://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", url)
            resolved = re.sub(r"#.*$", "", resolved)
            if resolved in pages:
                return FetchResult(url=resolved, body=pages[resolved].encode("utf-8"), content_type="text/html")
            if resolved in assets:
                return FetchResult(url=resolved, body=assets[resolved].encode("utf-8"), content_type="text/css")
            raise TimeoutError(f"missing {resolved}")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "DIcompanion"
            mirror_site(seed_url, out_dir, max_workers=4, fetcher=fetcher)

            self.assertTrue((out_dir / "index.html").exists())
            self.assertTrue((out_dir / "ch03.html").exists())
            self.assertTrue((out_dir / "booksidebar.css").exists())
            self.assertFalse((out_dir / "proxy" / "cover.jpg").exists())
            self.assertFalse((out_dir / "proxy" / "bg.png").exists())

            missing = (out_dir / "_logs" / "missing.txt").read_text(encoding="utf-8")
            self.assertIn("proxy/cover.jpg", missing)
            self.assertIn("proxy/bg.png", missing)

    def test_mirror_site_missing_log_includes_referencing_page(self):
        seed_url = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html"
        origin = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
        pages = {
            origin + "index.html": (
                '<html><body><a href="ch03.html">Chapter</a>'
                '<img src="proxy/cover.jpg"></body></html>'
            ),
        }

        def fetcher(url: str) -> FetchResult:
            resolved = re.sub(r"^https://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", url)
            resolved = re.sub(r"^http://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", resolved)
            resolved = re.sub(r"#.*$", "", resolved)
            if resolved in pages:
                return FetchResult(url=resolved, body=pages[resolved].encode("utf-8"), content_type="text/html")
            raise TimeoutError(f"missing {resolved}")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "DIcompanion"
            mirror_site(seed_url, out_dir, max_workers=2, fetcher=fetcher)

            missing = (out_dir / "_logs" / "missing.txt").read_text(encoding="utf-8")
            self.assertIn("proxy/cover.jpg", missing)
            self.assertIn("referenced_by=index.html", missing)
            self.assertIn("ch03.html", missing)
            self.assertIn("referenced_by=index.html", missing)

    def test_mirror_site_does_not_save_wayback_html_as_image(self):
        seed_url = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html"
        origin = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
        pages = {
            origin + "index.html": '<html><body><img src="proxy/cover.jpg"></body></html>',
        }

        def fetcher(url: str) -> FetchResult:
            resolved = re.sub(r"^https://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", url)
            resolved = re.sub(r"^http://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", resolved)
            resolved = re.sub(r"#.*$", "", resolved)
            if resolved in pages:
                return FetchResult(url=resolved, body=pages[resolved].encode("utf-8"), content_type="text/html")
            if resolved == origin + "proxy/cover.jpg":
                if "im_" in url:
                    return FetchResult(url=url, body=b"<!DOCTYPE html><title>Wayback Machine</title>", content_type="text/html")
                raise TimeoutError("origin timeout")
            raise TimeoutError(f"missing {resolved}")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "DIcompanion"
            mirror_site(seed_url, out_dir, max_workers=2, fetcher=fetcher)

            self.assertTrue((out_dir / "index.html").exists())
            self.assertFalse((out_dir / "proxy" / "cover.jpg").exists())

            missing = (out_dir / "_logs" / "missing.txt").read_text(encoding="utf-8")
            self.assertIn("proxy/cover.jpg", missing)

    def test_mirror_site_records_missing_pages_and_keeps_other_pages(self):
        seed_url = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/index.html"
        origin = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
        pages = {
            origin + "index.html": '<html><body><a href="ch03.html">ok</a><a href="ch04.html">missing</a></body></html>',
            origin + "ch03.html": "<html><body>ok</body></html>",
        }

        def fetcher(url: str) -> FetchResult:
            resolved = re.sub(r"^https://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", url)
            resolved = re.sub(r"^http://web\.archive\.org/web/\d+(?:[a-z_]+)?/", "", resolved)
            resolved = re.sub(r"#.*$", "", resolved)
            if resolved in pages:
                return FetchResult(url=resolved, body=pages[resolved].encode("utf-8"), content_type="text/html")
            raise TimeoutError(f"missing {resolved}")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "DIcompanion"
            mirror_site(seed_url, out_dir, max_workers=4, fetcher=fetcher)

            self.assertTrue((out_dir / "index.html").exists())
            self.assertTrue((out_dir / "ch03.html").exists())
            self.assertFalse((out_dir / "ch04.html").exists())

            missing = (out_dir / "_logs" / "missing.txt").read_text(encoding="utf-8")
            self.assertIn("ch04.html", missing)
