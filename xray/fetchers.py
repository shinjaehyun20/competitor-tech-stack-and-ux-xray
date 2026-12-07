"""Interchangeable sources of HTTP representations. A fixture miss never uses HTTP."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Protocol

import httpx

from .model import Response


class FetchError(RuntimeError):
    """A requested response could not be collected."""


class Fetcher(Protocol):
    def fetch(self, url: str) -> Response: ...


class FixtureFetcher:
    def __init__(self, directory: Path):
        self.directory = Path(directory).resolve()
        try:
            data = json.loads((self.directory / "manifest.json").read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("manifest.json의 최상위 값은 객체여야 합니다.")
            self.responses = data["responses"]
            self.recorded = data.get("observations", {})
            if not isinstance(self.responses, dict) or not isinstance(self.recorded, dict):
                raise ValueError("responses 및 observations는 객체여야 합니다.")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"픽스처 manifest.json을 읽을 수 없습니다: {exc}") from exc

    def fetch(self, url: str) -> Response:
        if url not in self.responses:
            raise FetchError("픽스처에 응답이 없습니다.")
        try:
            entry = self.responses[url]
            path = (self.directory / entry["body"]).resolve()
            if not path.is_relative_to(self.directory):
                raise ValueError("픽스처 디렉터리 외부의 파일을 참조합니다.")
            headers = {k.lower(): str(v) for k, v in entry["headers"].items()}
            return Response(url, int(entry["status"]), headers, path.read_bytes())
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
            raise FetchError(f"픽스처 응답을 읽을 수 없습니다: {exc}") from exc

    def recorded_resource(self, url: str) -> Response | None:
        return self.fetch(url) if url in self.responses else None

    def observations(self, url: str) -> list[tuple[dict, Response]]:
        result = []
        entries = self.recorded.get(url, [])
        if not isinstance(entries, list):
            raise FetchError("페이지의 요청 기록은 목록이어야 합니다.")
        for item in entries:
            try:
                target = item["url"]
                method = item["method"]
                if not isinstance(target, str) or not isinstance(method, str) or not method.strip():
                    raise TypeError("url과 method는 문자열이어야 합니다.")
                names = item.get("request_header_names", [])
                if not isinstance(names, list) or not all(isinstance(v, str) for v in names):
                    raise TypeError("request_header_names는 문자열 목록이어야 합니다.")
                info = {"url": target, "method": method, "request_header_names": names}
                result.append((info, self.fetch(target)))
            except (TypeError, KeyError, AttributeError) as exc:
                raise FetchError(f"요청 기록 형식이 잘못되었습니다: {exc}") from exc
        return result


class LiveFetcher:
    def __init__(self, *, timeout: float = 10.0, max_bytes: int = 2 * 1024 * 1024,
                 transport: httpx.BaseTransport | None = None):
        self.max_bytes = max_bytes
        self.client = httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    def __enter__(self) -> LiveFetcher:
        return self

    def __exit__(self, *exc) -> None:
        self.client.close()

    def fetch(self, url: str) -> Response:
        # Redirects are handled in the crawler so a Location never widens its scope.
        # Use an independent request (no cookies from prior requests).
        try:
            request = httpx.Request("GET", url, headers={"user-agent": "competitor-ux-xray/1.0"})
            raw = self.client.send(request, stream=True)
            try:
                data = bytearray()
                for chunk in raw.iter_bytes(chunk_size=65536):
                    if len(data) + len(chunk) > self.max_bytes:
                        raise FetchError(f"응답 본문이 {self.max_bytes:,}바이트 한도를 초과합니다.")
                    data.extend(chunk)
                return Response(str(raw.url), raw.status_code, dict(raw.headers), bytes(data))
            finally:
                raw.close()
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise FetchError(f"HTTP 요청 실패 ({type(exc).__name__})") from exc


def _store(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


class CachedFetcher:
    """Cache successful responses and redirects. The URL index is committed last."""

    def __init__(self, fetcher: Fetcher, directory: Path):
        self.fetcher = fetcher
        self.directory = Path(directory)

    def fetch(self, url: str) -> Response:
        key = hashlib.sha256(url.encode()).hexdigest()
        index = self.directory / "responses" / f"{key}.json"
        try:
            entry = json.loads(index.read_bytes())
            digest = entry["sha256"]
            if not isinstance(digest, str) or len(digest) != 64 or not all(
                c in "0123456789abcdef" for c in digest
            ):
                raise ValueError("잘못된 캐시 해시")
            body = (self.directory / "bodies" / digest).read_bytes()
            if (entry["request_url"] == url and isinstance(entry["url"], str)
                    and isinstance(entry["status"], int) and isinstance(entry["headers"], dict)
                    and all(isinstance(k, str) and isinstance(v, str) for k, v in entry["headers"].items())
                    and hashlib.sha256(body).hexdigest() == digest):
                return Response(entry["url"], entry["status"], entry["headers"], body)
        except (FileNotFoundError, TypeError, KeyError, ValueError):
            pass

        response = self.fetcher.fetch(url)
        if 200 <= response.status < 400:
            digest = hashlib.sha256(response.body).hexdigest()
            _store(self.directory / "bodies" / digest, response.body)
            entry = {"request_url": url, "url": response.url, "status": response.status,
                     "headers": response.headers, "sha256": digest}
            _store(index, json.dumps(entry, ensure_ascii=False, sort_keys=True).encode())
        return response

    def recorded_resource(self, url: str) -> Response | None:
        recorded = getattr(self.fetcher, "recorded_resource", None)
        return recorded(url) if recorded else None

    def observations(self, url: str) -> list[tuple[dict, Response]]:
        observed = getattr(self.fetcher, "observations", None)
        return observed(url) if observed else []
