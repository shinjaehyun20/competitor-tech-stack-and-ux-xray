"""Attach requests already recorded in a local HAR to their originating document."""

import base64
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .collector import normalize_url
from .fetchers import Fetcher
from .javascript import endpoint_pattern
from .model import Response

_MAX_HAR = 64 * 1024 * 1024
_MAX_BODY = 2 * 1024 * 1024
_REQUEST_TYPES = {"xhr", "xmlhttprequest", "fetch"}


def _headers(message: dict) -> dict[str, str]:
    fields = message.get("headers")
    if not isinstance(fields, list):
        return {}
    return {header["name"].lower(): header["value"] for header in fields
            if isinstance(header, dict) and isinstance(header.get("name"), str)
            and isinstance(header.get("value"), str)}


def _kind(entry: dict) -> str:
    kind = entry.get("_resourceType")
    if not kind and isinstance(entry.get("_cause"), dict):  # Firefox HAR export
        kind = entry["_cause"].get("type")
    return kind.lower() if isinstance(kind, str) else ""


def _mime(response: dict) -> str:
    content = response.get("content")
    value = content.get("mimeType") if isinstance(content, dict) else None
    if not isinstance(value, str) or not value.strip():
        value = _headers(response).get("content-type", "")
    return value.partition(";")[0].strip().lower()


def _documents(entries):
    documents = defaultdict(set)
    for entry in entries:
        ref = entry.get("pageref")
        if not isinstance(ref, str) or not ref:
            continue
        request, response = entry["request"], entry["response"]
        kind, headers = _kind(entry), _headers(request)
        if _mime(response) not in {"text/html", "application/xhtml+xml"}:
            continue
        # Multiple frames or navigations can share a page ID. Keep all document
        # candidates so a later association can reject an ambiguous page ID.
        if kind not in {"document", "subdocument"}:
            if kind or headers.get("sec-fetch-dest", "").lower() not in {"document", "iframe", "frame"}:
                continue
        document = normalize_url(request.get("url"))
        if document:
            documents[ref].add(document)
    return documents


def _page_for(entry, headers, target, documents):
    ref = entry.get("pageref")
    candidates = documents.get(ref, set()) if isinstance(ref, str) else set()
    referer = normalize_url(headers.get("referer"))
    if not referer:
        return next(iter(candidates)) if len(candidates) == 1 else None
    parts = urlsplit(referer)
    origin_only = parts.path == "/" and not parts.query
    if candidates:
        # Cross-origin requests often send just the origin, even from subpages.
        if len(candidates) == 1 and origin_only:
            document = next(iter(candidates))
            if urlsplit(document)[:2] == parts[:2]:
                return document
        if origin_only and len(candidates) > 1:
            return None
        return referer if referer in candidates else None
    if origin_only and parts[:2] != urlsplit(target)[:2]:
        return None
    return referer


def _body(response, mime):
    if mime != "application/json" and not mime.endswith("+json"):
        return b""
    content = response.get("content")
    if not isinstance(content, dict) or not isinstance(content.get("text"), str):
        return b""
    text = content["text"]
    encoding = content.get("encoding")
    try:
        if encoding == "base64" and len(text) <= (_MAX_BODY + 2) // 3 * 4:
            body = base64.b64decode(text, validate=True)
        elif not encoding and len(text) <= _MAX_BODY:
            body = text.encode("utf-8")
        else:
            return b""
    except (ValueError, UnicodeError):
        return b""
    return body if len(body) <= _MAX_BODY else b""


class HarFetcher:
    def __init__(self, fetcher: Fetcher, path: Path):
        self.fetcher = fetcher
        with Path(path).open("rb") as stream:
            data = stream.read(_MAX_HAR + 1)
        if len(data) > _MAX_HAR:
            raise ValueError("HAR 파일 크기는 64 MiB 이하여야 합니다.")
        self.sha256 = hashlib.sha256(data).hexdigest()
        archive = json.loads(data)
        log = archive.get("log") if isinstance(archive, dict) else None
        if not isinstance(log, dict) or log.get("version") != "1.2" or not isinstance(log.get("entries"), list):
            raise ValueError("HAR 1.2의 log.entries 배열이 필요합니다.")
        entries = [e for e in log["entries"] if isinstance(e, dict)
                   and isinstance(e.get("request"), dict) and isinstance(e.get("response"), dict)]
        documents = _documents(entries)
        self.recorded = defaultdict(list)
        for entry in entries:
            request, response = entry["request"], entry["response"]
            headers, kind = _headers(request), _kind(entry)
            if kind not in _REQUEST_TYPES and (kind or headers.get("x-requested-with", "").lower() != "xmlhttprequest"):
                continue
            target = normalize_url(request.get("url"))
            method, status = request.get("method"), response.get("status")
            if not target or not isinstance(method, str) or not re.fullmatch(r"[A-Za-z]{1,20}", method):
                continue
            if type(status) is not int or not 100 <= status <= 599:
                continue
            page = _page_for(entry, headers, target, documents)
            if page:
                pattern = endpoint_pattern(target, page)
                mime = _mime(response)
                info = {"url": pattern, "method": method.upper(), "request_header_names": list(headers)}
                observed = Response(pattern, status, {"content-type": mime}, _body(response, mime))
                self.recorded[page].append((info, observed))

    def fetch(self, url: str) -> Response:
        return self.fetcher.fetch(url)

    def recorded_resource(self, url: str) -> Response | None:
        lookup = getattr(self.fetcher, "recorded_resource", None)
        return lookup(url) if lookup else None

    def observations(self, url: str) -> list[tuple[dict, Response]]:
        lookup = getattr(self.fetcher, "observations", None)
        existing = lookup(url) if lookup else []
        return [*existing, *self.recorded.get(normalize_url(url), [])]
