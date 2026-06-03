#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen


BOOK_ROOT = "http://dicomp.arri.de/digital/digital_systems/DIcompanion/"
WAYBACK_PREFIX = "https://web.archive.org/web/"
IN_SCOPE_HOSTS = {"dicomp.arri.de", "web.archive.org"}
ASSET_EXTENSIONS = (".css", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".woff", ".woff2", ".ttf", ".eot")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".svg")
WAYBACK_TIMESTAMPS = (
    "20240618222504",
    "20231210230511",
    "20230226235747",
    "20220126074725",
)


def _is_archive_noise_url(url: str) -> bool:
    return url.startswith("https://web-static.archive.org/") or url.startswith("//archive.org/") or "archive.org/includes" in url


def _is_extension_url(url: str) -> bool:
    return url.startswith("chrome-extension://") or url.startswith("moz-extension://")


def _origin_base_url(base_url: str) -> str:
    if base_url.startswith(WAYBACK_PREFIX):
        match = re.search(r"/web/\d+(?:[a-z_]+)?/(https?://.+)$", base_url)
        if match:
            return match.group(1)
    return base_url


def _origin_path(url: str) -> str:
    parsed = urlparse(url)
    if parsed.netloc == "web.archive.org":
        match = re.search(r"/web/\d+(?:[a-z_]+)?/(https?://.+)$", url)
        if match:
            parsed = urlparse(match.group(1))
    return parsed.path


def _normalize_book_target(url: str, base_url: str) -> str | None:
    if not url or url.startswith(("javascript:", "mailto:", "tel:", "data:")):
        return None
    if _is_archive_noise_url(url) or _is_extension_url(url):
        return None

    if url.startswith("/web/") and "http://dicomp.arri.de/" in url:
        absolute = "https://web.archive.org" + url
    else:
        absolute = urljoin(_origin_base_url(base_url), url)
    parsed = urlparse(absolute)
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.netloc not in IN_SCOPE_HOSTS:
        return None
    if "dicomp.arri.de" not in parsed.netloc and "web.archive.org" not in parsed.netloc:
        return None

    path = _origin_path(absolute)
    if not path.startswith("/digital/digital_systems/DIcompanion/"):
        return None

    target = path.removeprefix("/digital/digital_systems/DIcompanion/").lstrip("/")
    if not target:
        return None
    if target.endswith(".html") or target.endswith(ASSET_EXTENSIONS):
        return target + (f"#{parsed.fragment}" if parsed.fragment else "")
    return None


class _LinkCollector(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        candidate = None
        if tag == "a":
            candidate = attrs_dict.get("href")
        elif tag in {"img", "script"}:
            candidate = attrs_dict.get("src")
        elif tag == "link":
            candidate = attrs_dict.get("href")
        if candidate is None:
            return
        normalized = _normalize_book_target(candidate, self.base_url)
        if normalized is not None:
            self.links.append(normalized)


def extract_book_links(html: str, base_url: str) -> list[str]:
    collector = _LinkCollector(base_url)
    collector.feed(html)
    result: list[str] = []
    seen: set[str] = set()
    for link in collector.links:
        if link not in seen:
            seen.add(link)
            result.append(link)
    return result


def classify_targets(links: Iterable[str]) -> tuple[list[str], list[str]]:
    pages: list[str] = []
    assets: list[str] = []
    for link in links:
        target = link.split("#", 1)[0]
        if target.endswith(".html"):
            pages.append(link)
        else:
            assets.append(link)
    return pages, assets


def strip_archive_noise(html: str) -> str:
    cleaned = html
    cleaned = re.sub(r'(?is)<link[^>]+href="https://web-static\.archive\.org/[^"]+"[^>]*/?>', "", cleaned)
    cleaned = re.sub(r'(?is)<script[^>]+src="[^"]*(?:archive\.org|web-static\.archive\.org)[^"]*"[^>]*></script>', "", cleaned)
    cleaned = re.sub(r"(?is)<script[^>]*>.*?(?:bundle-playback|wombat|ruffle|athena).*?</script>", "", cleaned)
    cleaned = re.sub(r'(?is)<div[^>]+id="wm-ipp"[^>]*>.*?</div>', "", cleaned)
    cleaned = re.sub(r"(?is)<!-- BEGIN WAYBACK TOOLBAR INSERT -->.*?<!-- END WAYBACK TOOLBAR INSERT -->", "", cleaned)
    cleaned = re.sub(r"(?is)<deepl-input-controller.*?</deepl-input-controller>", "", cleaned)
    cleaned = re.sub(r'(?is)<iframe[^>]+chrome-extension://[^>]*>.*?</iframe>', "", cleaned)
    cleaned = re.sub(r'\sdata-savepage-[a-z-]+="[^"]*"', "", cleaned)
    cleaned = re.sub(r'\sstyle="--wm-toolbar-height:[^"]*"', "", cleaned)
    cleaned = cleaned.replace("chrome-extension://", "")
    return cleaned


@dataclass(frozen=True)
class FetchResult:
    url: str
    body: bytes
    content_type: str


@dataclass(frozen=True)
class MissingRecord:
    resource: str
    url: str
    referenced_by: tuple[str, ...]


class InvalidFetchedContentError(RuntimeError):
    pass


def fetch_url(url: str) -> FetchResult:
    request = Request(url, headers={"User-Agent": "zhxARRICOMPANION2DI/1.0"})
    with urlopen(request, timeout=30) as response:
        body = response.read()
        content_type = response.headers.get_content_type() or "application/octet-stream"
        final_url = response.geturl() or url
    return FetchResult(final_url, body, content_type)


def fetch_with_fallback(url: str, fetcher: Callable[[str], FetchResult] = fetch_url) -> FetchResult:
    last_error: Exception | None = None
    for candidate in _candidate_fallbacks(url):
        try:
            result = fetcher(candidate)
            _validate_fetched_content(url, result)
            return result
        except (HTTPError, URLError, TimeoutError, UnicodeDecodeError, OSError, InvalidFetchedContentError) as exc:
            last_error = exc
    raise RuntimeError(f"failed to fetch {url}: {last_error}")


def mirror_one_page(url: str, output_path: Path) -> None:
    result = fetch_url(url)
    text = result.body.decode("utf-8", errors="replace")
    text = strip_archive_noise(text)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8")


def _candidate_fallbacks(url: str) -> list[str]:
    if url.startswith(WAYBACK_PREFIX):
        return [url]
    parsed = urlparse(url)
    if parsed.netloc != "dicomp.arri.de":
        return [url]
    replay_mod = _wayback_replay_modifier(url)
    candidates = [url]
    for timestamp in WAYBACK_TIMESTAMPS:
        candidates.append(f"{WAYBACK_PREFIX}{timestamp}{replay_mod}/{url}")
        candidates.append(f"http://web.archive.org/web/{timestamp}{replay_mod}/{url}")
    return candidates


def _wayback_replay_modifier(url: str) -> str:
    path = _origin_path(url).lower()
    if path.endswith(".css"):
        return "cs_"
    if path.endswith(IMAGE_EXTENSIONS):
        return "im_"
    return ""


def _looks_like_html(body: bytes) -> bool:
    sample = body[:512].lstrip().lower()
    return sample.startswith(b"<!doctype html") or sample.startswith(b"<html")


def _looks_like_wayback_wrapper(body: bytes) -> bool:
    sample = body[:4096].lower()
    return _looks_like_html(body) and (
        b"wayback machine" in sample
        or b"wm-ipp" in sample
        or b"archive.org" in sample
        or b"bundle-playback" in sample
    )


def _validate_fetched_content(requested_url: str, result: FetchResult) -> None:
    path = _origin_path(requested_url).lower()
    if path.endswith(".html"):
        return
    if path.endswith(".css"):
        if _looks_like_wayback_wrapper(result.body):
            raise InvalidFetchedContentError(f"expected css, got wayback html for {requested_url}")
        return
    if path.endswith(ASSET_EXTENSIONS) and _looks_like_wayback_wrapper(result.body):
        raise InvalidFetchedContentError(f"expected asset, got wayback html for {requested_url}")


def mirror_with_fallback(url: str, output_path: Path, fetcher: Callable[[str], FetchResult] = fetch_url) -> str:
    result = fetch_with_fallback(url, fetcher=fetcher)
    text = result.body.decode("utf-8", errors="replace")
    text = strip_archive_noise(text)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8")
    return result.url


def _local_path_for_url(url: str) -> Path:
    parsed = urlparse(url)
    path = _origin_path(url)
    if path.startswith("/digital/digital_systems/DIcompanion/"):
        path = path.removeprefix("/digital/digital_systems/DIcompanion/")
    else:
        path = path.lstrip("/")
    if not path:
        path = "index.html"
    return Path(path)


def _canonical_local_key(value: str) -> str:
    if "://" not in value and not value.startswith("/web/"):
        return value.split("#", 1)[0]
    return _local_path_for_url(value).as_posix()


def _format_missing_record(record: MissingRecord) -> str:
    referenced_by = ",".join(sorted(dict.fromkeys(record.referenced_by)))
    return f"resource={record.resource}\nurl={record.url}\nreferenced_by={referenced_by}"


def _upsert_missing_record(
    records: dict[str, MissingRecord],
    key: str,
    url: str,
    referrer: str | None,
) -> None:
    existing = records.get(key)
    if existing is None:
        records[key] = MissingRecord(
            resource=key,
            url=url,
            referenced_by=() if referrer is None else (referrer,),
        )
        return

    referenced_by = existing.referenced_by
    if referrer is not None and referrer not in referenced_by:
        referenced_by = referenced_by + (referrer,)
    records[key] = MissingRecord(resource=existing.resource, url=url, referenced_by=referenced_by)


def _rewrite_html_links(html: str, current_url: str, base_dir: Path) -> str:
    base = _origin_base_url(current_url)

    def repl(match: re.Match[str]) -> str:
        attr = match.group("attr")
        value = match.group("value")
        normalized = _normalize_book_target(value, base)
        if normalized is None:
            return match.group(0)
        file_part, _, fragment = normalized.partition("#")
        replacement = file_part
        if fragment:
            replacement = f"{replacement}#{fragment}"
        return f'{attr}="{replacement}"'

    return re.sub(r'(?P<attr>href|src)="(?P<value>[^"]+)"', repl, html)


def _rewrite_css_urls(css: str, current_url: str) -> str:
    base = _origin_base_url(current_url)

    def repl(match: re.Match[str]) -> str:
        raw = match.group("url")
        normalized = _normalize_book_target(raw, base)
        if normalized is None:
            return match.group(0)
        file_part = normalized.split("#", 1)[0]
        return f'url("{file_part}")'

    return re.sub(r'url\((?P<q>[\'"]?)(?P<url>[^)\'"]+)(?P=q)\)', repl, css)


def extract_css_links(css: str, base_url: str) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r'url\((?P<q>[\'"]?)(?P<url>[^)\'"]+)(?P=q)\)', css):
        normalized = _normalize_book_target(match.group("url"), base_url)
        if normalized is None:
            continue
        normalized = normalized.split("#", 1)[0]
        if normalized not in seen:
            seen.add(normalized)
            links.append(normalized)
    return links


def mirror_site(
    seed_url: str,
    out_dir: Path,
    max_workers: int = 4,
    fetcher: Callable[[str], FetchResult] = fetch_url,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = out_dir / "_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    page_queue: list[str] = [seed_url]
    seen_pages: set[str] = set()
    seen_assets: set[str] = set()
    missing_records: dict[str, MissingRecord] = {}

    while page_queue:
        batch: list[str] = []
        while page_queue:
            candidate = page_queue.pop(0)
            key = _canonical_local_key(candidate)
            if key in seen_pages:
                continue
            seen_pages.add(key)
            batch.append(candidate)

        if not batch:
            break

        page_results: list[tuple[str, FetchResult, str]] = []
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map = {executor.submit(fetch_with_fallback, candidate, fetcher): candidate for candidate in batch}
            for future in as_completed(future_map):
                requested_url = future_map[future]
                try:
                    result = future.result()
                except Exception:
                    page_key = _canonical_local_key(requested_url)
                    _upsert_missing_record(
                        missing_records,
                        page_key,
                        requested_url,
                        None,
                    )
                    continue
                missing_records.pop(_canonical_local_key(requested_url), None)
                missing_records.pop(_canonical_local_key(result.url), None)
                page_results.append((requested_url, result, result.body.decode("utf-8", errors="replace")))

        discovered_assets: set[str] = set()
        for requested_url, result, html in page_results:
            cleaned = strip_archive_noise(html)
            links = extract_book_links(cleaned, result.url)
            pages, assets = classify_targets(links)
            for page in pages:
                page_key = _canonical_local_key(page)
                if page_key not in seen_pages:
                    page_queue.append(urljoin(_origin_base_url(result.url), page))
                    _upsert_missing_record(
                        missing_records,
                        page_key,
                        urljoin(_origin_base_url(result.url), page),
                        _canonical_local_key(result.url),
                    )
            for asset in assets:
                asset_key = _canonical_local_key(asset)
                if asset_key not in seen_assets:
                    discovered_assets.add(asset_key)
                    _upsert_missing_record(
                        missing_records,
                        asset_key,
                        urljoin(_origin_base_url(result.url), asset),
                        _canonical_local_key(result.url),
                    )

            output_path = out_dir / _local_path_for_url(result.url)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            rewritten = _rewrite_html_links(cleaned, result.url, out_dir)
            output_path.write_text(rewritten, encoding="utf-8")

        if discovered_assets:
            asset_queue = [urljoin(_origin_base_url(seed_url), asset) for asset in discovered_assets]
            while asset_queue:
                asset_batch: list[str] = []
                while asset_queue:
                    candidate = asset_queue.pop(0)
                    asset_key = _canonical_local_key(candidate)
                    if asset_key in seen_assets:
                        continue
                    seen_assets.add(asset_key)
                    asset_batch.append(candidate)
                if not asset_batch:
                    break
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    future_map = {executor.submit(fetch_with_fallback, asset, fetcher): asset for asset in asset_batch}
                    for future in as_completed(future_map):
                        asset = future_map[future]
                        try:
                            result = future.result()
                        except Exception:
                            continue
                        missing_records.pop(_canonical_local_key(asset), None)
                        missing_records.pop(_canonical_local_key(result.url), None)
                        asset_path = out_dir / _local_path_for_url(result.url if result.url else asset)
                        asset_path.parent.mkdir(parents=True, exist_ok=True)
                        if result.content_type == "text/css" or asset_path.suffix == ".css":
                            css = result.body.decode("utf-8", errors="replace")
                            for nested_asset in extract_css_links(css, result.url):
                                if _canonical_local_key(nested_asset) not in seen_assets:
                                    nested_url = urljoin(_origin_base_url(result.url), nested_asset)
                                    asset_queue.append(nested_url)
                                    nested_key = _canonical_local_key(nested_asset)
                                    record = missing_records.get(nested_key)
                                    if record is None:
                                        missing_records[nested_key] = MissingRecord(
                                            resource=nested_key,
                                            url=nested_url,
                                            referenced_by=(_canonical_local_key(result.url),),
                                        )
                                    else:
                                        missing_records[nested_key] = MissingRecord(
                                            resource=record.resource,
                                            url=nested_url,
                                            referenced_by=record.referenced_by + (_canonical_local_key(result.url),),
                                        )
                            css = _rewrite_css_urls(css, result.url)
                            asset_path.write_text(css, encoding="utf-8")
                        else:
                            asset_path.write_bytes(result.body)

    if missing_records:
        missing_path = logs_dir / "missing.txt"
        missing_path.write_text(
            "\n\n".join(_format_missing_record(missing_records[key]) for key in sorted(missing_records)) + "\n",
            encoding="utf-8",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mirror the ARRI DI Companion into a cleaned offline copy.")
    parser.add_argument("seed_url", nargs="?", default=BOOK_ROOT + "index.html")
    parser.add_argument("--out", default="DIcompanion", help="Output directory.")
    parser.add_argument("--workers", type=int, default=4, help="Maximum concurrent fetch workers.")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    mirror_site(args.seed_url, out_dir, max_workers=args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
