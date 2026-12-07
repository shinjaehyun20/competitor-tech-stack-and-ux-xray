"""Bounded document crawling and extraction of resources named in public HTML."""

from __future__ import annotations

import re
from collections import deque
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag

from .fetchers import FetchError, Fetcher
from .model import Crawl, Page, Resource, Response, evidence

REDIRECTS = {301, 302, 303, 307, 308}
ASSET_LIMIT = 40  # at most this many linked script/style requests per document
NON_HTML = re.compile(
    r"\.(?:avif|bmp|css|csv|eot|gif|ico|jpe?g|js|json|mjs|mp[34]|ogg|pdf|png|"
    r"svg|tiff?|ttf|wasm|web[mp]|woff2?|xml|zip)$", re.I
)
SRCSET = re.compile(r"(?:^|,\s*)(data:[^\s]+|[^,\s]+)(?:\s+[^,]*)?", re.I)
LINK_AS = {"script", "style", "image", "font", "audio", "video", "track", "document"}


def normalize_url(url: str, base: str | None = None) -> str | None:
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or "\\" in url or any(ord(c) < 32 for c in url):
        return None
    try:
        parts = urlsplit(urljoin(base or "", url))
        host = parts.hostname
        if parts.scheme not in {"https", "http"} or not host or parts.username is not None:
            return None
        if any(c.isspace() for c in host):
            return None
        host = host.encode("idna").decode("ascii").lower()
        host = f"[{host}]" if ":" in host else host
        port = parts.port
        if port is not None and (parts.scheme, port) not in {("http", 80), ("https", 443)}:
            host += f":{port}"
        return urlunsplit((parts.scheme, host, parts.path or "/", parts.query, ""))
    except (UnicodeError, ValueError):
        return None


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


def _allowed_redirect(start: str, current: str, dest: str, seed: bool) -> bool:
    if _origin(start) == _origin(dest) and not (
        urlsplit(current).scheme == "https" and urlsplit(dest).scheme == "http"
    ):
        return True
    if not seed:
        return False
    source = urlsplit(start)
    target = urlsplit(dest)
    if urlsplit(current).scheme == "https" and target.scheme == "http":
        return False
    hosts_match = (
        target.hostname == source.hostname or
        target.hostname == f"www.{source.hostname}" or
        source.hostname == f"www.{target.hostname}"
    )
    return hosts_match and source.port == target.port


def _get(url: str, fetcher: Fetcher, *, seed: bool = False,
         redirects: list[dict] | None = None) -> Response:
    seen = set()
    current = url
    for _ in range(6):
        if current in seen:
            raise FetchError("리디렉션 순환을 관측했습니다.")
        seen.add(current)
        response = fetcher.fetch(current)
        final = normalize_url(response.url)
        if not final or not _allowed_redirect(url, current, final, seed):
            raise FetchError("응답 URL이 최초 요청의 출처 범위를 벗어납니다.")
        if response.status in REDIRECTS:
            dest = normalize_url(response.headers.get("location", ""), final)
            if not dest or not _allowed_redirect(url, final, dest, seed):
                raise FetchError("동일 출처 범위에서 따라갈 수 없는 리디렉션입니다.")
            if redirects is not None:
                redirects.append(evidence(final, f"HTTP {response.status} Location → {dest}"))
            current = dest
            continue
        if not 200 <= response.status < 300:
            raise FetchError(f"HTTP {response.status} 응답입니다.")
        return response
    raise FetchError("리디렉션 5회 한도를 초과합니다.")


def _resource_refs(tag: Tag):
    if tag.name == "link":
        rel = {str(value).lower() for value in tag.get("rel", [])}
        if "stylesheet" in rel:
            yield "style", tag.get("href")
        elif "modulepreload" in rel:
            yield "script", tag.get("href")
        elif "preload" in rel:
            kind = str(tag.get("as", "")).lower()
            yield kind if kind in LINK_AS else "other", tag.get("href")
            if kind == "image":
                yield from _srcset(tag.get("imagesrcset", ""))
        elif "icon" in rel or "apple-touch-icon" in rel:
            yield "image", tag.get("href")
    elif tag.name == "source":
        parent = tag.parent.name if tag.parent else None
        if parent == "picture":
            yield from _srcset(tag.get("srcset", ""))
        elif parent in {"audio", "video"}:
            yield parent, tag.get("src")
    elif tag.name == "img":
        yield "image", tag.get("src")
        yield from _srcset(tag.get("srcset", ""))
    elif tag.name == "input" and str(tag.get("type", "")).lower() == "image":
        yield "image", tag.get("src")
    elif tag.name == "video":
        yield "video", tag.get("src")
        yield "image", tag.get("poster")
    elif tag.name in {"script", "audio", "track", "embed", "iframe", "object"}:
        kind = {"iframe": "document", "embed": "other", "object": "other"}.get(tag.name, tag.name)
        yield kind, tag.get("data" if tag.name == "object" else "src")


def _srcset(value: str):
    for match in SRCSET.finditer(value.strip()):
        yield "image", match.group(1)


def document_base(soup: BeautifulSoup, url: str) -> str:
    base = soup.find("base", href=True)
    return (normalize_url(base["href"], url) if base else None) or url


def _error(errors: list, url: str, reason: str) -> None:
    errors.append({"url": url, "reason": reason, "evidence": [evidence(url, reason)]})


def _code_response(url: str, kind: str, fetcher: Fetcher) -> Response:
    response = _get(url, fetcher)
    mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime in {"", "application/octet-stream", "text/plain"}:
        return response
    if kind == "style" and mime == "text/css":
        return response
    if kind == "script" and mime in {
        "application/ecmascript", "application/javascript", "application/x-javascript",
        "text/ecmascript", "text/javascript", "text/jscript",
    }:
        return response
    raise FetchError(f"HTML {kind} 참조와 응답 Content-Type({mime})이 다릅니다.")


def _resources(soup, base, fetcher, saved, errors):
    refs: dict[str, str] = {}
    for tag in soup.find_all(["link", "script", "img", "source", "input", "video",
                              "audio", "track", "embed", "iframe", "object"]):
        for kind, raw in _resource_refs(tag):
            url = normalize_url(raw, base)
            if url:
                if refs.get(url) == "other" or url not in refs:
                    refs[url] = kind

    recorded = getattr(fetcher, "recorded_resource", None)
    assets = []
    requested = 0
    skipped = 0
    for url, kind in refs.items():
        response = saved.get(url)
        if url not in saved:
            try:
                if kind in {"script", "style"}:
                    if requested >= ASSET_LIMIT:
                        skipped += 1
                    else:
                        requested += 1
                        response = saved[url] = _code_response(url, kind, fetcher)
                elif recorded:
                    response = recorded(url)
                    if response and 200 <= response.status < 300:
                        saved[url] = response
                    else:
                        response = None
            except FetchError as exc:
                saved[url] = None
                _error(errors, url, str(exc))
        assets.append(Resource(url, kind, response))
    if skipped:
        _error(errors, base, f"페이지당 스크립트·스타일 {ASSET_LIMIT}개 한도로 {skipped}개 본문 미수집.")
    return assets


def _links(soup: BeautifulSoup, base: str, root: str):
    seen = set()
    for a in soup.find_all(["a", "area"], href=True):
        raw = a["href"].strip()
        if not raw or raw.startswith("#") or a.has_attr("download"):
            continue
        dest = normalize_url(raw, base)
        if not dest or _origin(dest) != _origin(root) or NON_HTML.search(urlsplit(dest).path):
            continue
        label = (a.get("aria-label") or a.get_text(" ", strip=True)
                 or a.get("alt") or a.get("title") or "").strip()
        if (dest, label) not in seen:
            seen.add((dest, label))
            yield dest, label, f"<{a.name} href={raw!r}>"


def crawl(root: str, fetcher: Fetcher, depth: int = 2, max_pages: int = 20) -> Crawl:
    """Breadth-first search. A failed document attempt also consumes a page slot."""
    root = normalize_url(root)
    if not root or depth < 0 or max_pages < 1:
        raise ValueError("유효한 HTTP(S) URL, depth ≥ 0, max_pages ≥ 1이 필요합니다.")
    result = Crawl(root, [], [], [])
    queue = deque([(root, [root])])
    scheduled = {root}
    visited = set()
    assets: dict[str, Response | None] = {}
    attempts = 0
    canonical_root = root
    aliases = {}
    while queue and attempts < max_pages:
        url, path = queue.popleft()
        if url in visited:
            continue
        attempts += 1
        try:
            redirects = []
            response = _get(url, fetcher, seed=(url == root), redirects=redirects)
            final = normalize_url(response.url)
            if final != url:
                aliases[url] = (final, redirects)
            if url == root:
                canonical_root = final
            if final in visited:
                continue
            content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if content_type not in {"text/html", "application/xhtml+xml"}:
                # When Content-Type is absent accept only recognisable HTML markup.
                if content_type or not re.match(rb"\s*<(?:!doctype\s+html|html|head|body)\b",
                                                response.body[:512], re.I):
                    raise FetchError(f"HTML 문서가 아닙니다 (Content-Type={content_type or '없음'}).")
        except FetchError as exc:
            _error(result.errors, url, str(exc))
            continue

        visited.update((url, final))
        scheduled.add(final)
        soup = BeautifulSoup(response.text, "html.parser")
        base = document_base(soup, final)
        resources = _resources(soup, base, fetcher, assets, result.errors)
        page = Page(response, soup, resources, len(path) - 1, path[:-1] + [final])
        observed = getattr(fetcher, "observations", None)
        if observed:
            try:
                page.observations.extend(observed(final))
            except FetchError as exc:
                _error(result.errors, final, str(exc))
        result.pages.append(page)
        for target, label, observation in _links(soup, base, canonical_root):
            result.edges.append({"from": final, "to": target, "label": label,
                                 "evidence": [evidence(final, observation)]})
            if page.depth < depth and target not in scheduled:
                scheduled.add(target)
                queue.append((target, page.path + [target]))
    # Join incoming links to the final document and retain the redirect as evidence.
    for edge in result.edges:
        if edge["to"] in aliases:
            edge["to"], redirects = aliases[edge["to"]]
            edge["evidence"].extend(redirects)
    return result
