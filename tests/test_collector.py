from pathlib import Path

import httpx
import pytest

from xray.collector import crawl, normalize_url
from xray.fetchers import CachedFetcher, FetchError, FixtureFetcher, LiveFetcher
from xray.model import Response

ROOT = "https://example.test/"
FIXTURES = Path(__file__).parent / "fixtures"


class StubFetcher:
    def __init__(self, responses):
        self.responses = responses
        self.requests = []

    def fetch(self, url):
        self.requests.append(url)
        result = self.responses[url]
        if isinstance(result, Response):
            return result
        return Response(url, 200, {"Content-Type": "text/html"}, result.encode())


@pytest.mark.parametrize(("limit", "budget", "expected_paths"), [
    (0, 20, ["/"]),
    (1, 20, ["/", "/first", "/second"]),
    (2, 2, ["/", "/first"]),
    (2, 20, ["/", "/first", "/second", "/deep"]),
])
def test_breadth_first_bounds_and_first_entry_path(limit, budget, expected_paths):
    stub = StubFetcher({
        ROOT: '<a href="/first">하나</a><a href="/second">둘</a><a href="/first#top">중복</a>',
        ROOT + "first": '<a href="/deep">깊이</a><a href="/">홈</a>',
        ROOT + "second": '<a href="/deep">깊이</a>',
        ROOT + "deep": '<a href="https://external.test/out">외부</a>',
    })
    result = crawl(ROOT, stub, limit, budget)
    assert not result.errors
    assert [httpx.URL(p.response.url).path for p in result.pages] == expected_paths
    assert len(stub.requests) == len(expected_paths)
    assert all(edge["evidence"] and edge["to"].startswith(ROOT) for edge in result.edges)
    if "/deep" in expected_paths:
        assert result.pages[-1].path == [ROOT, ROOT + "first", ROOT + "deep"]


def test_redirect_scope_failures_and_content_types():
    alias = ROOT + "alias"
    target = ROOT + "new"
    stub = StubFetcher({
        ROOT: '<a href="alias">이동</a><a href="external">외부</a><a href="data">문서</a>',
        alias: Response(alias, 302, {"Location": "new"}, b""),
        target: "<h1>새 경로</h1>",
        ROOT + "external": Response(ROOT + "external", 301, {"Location": "https://outside.test/"}, b""),
        ROOT + "data": Response(ROOT + "data", 200, {"Content-Type": "application/json"}, b"{}"),
    })
    result = crawl(ROOT, stub, 1, 4)
    assert [p.response.url for p in result.pages] == [ROOT, target]
    assert result.pages[-1].path == [ROOT, target]
    assert len(result.errors) == 2
    assert all(error["evidence"] for error in result.errors)
    assert not any(url.startswith("https://outside.test") for url in stub.requests)


def test_live_reads_linked_code_only_and_strips_cookies():
    requests = []
    document = """
      <base href="/pages/"><a href="catalog">책장</a>
      <img src="hero.png" srcset="hero.png 1x, hero-2x.png 2x">
      <script src="code.js"></script><script src="code.js"></script>
      <script>fetch('/api/private')</script>
    """

    def handle(request):
        requests.append(request)
        if request.url.path == "/":
            return httpx.Response(200, text=document, headers={
                "content-type": "text/html", "set-cookie": "id=fixture; Path=/"
            })
        return httpx.Response(200, text="fetch('/api/items')", headers={"content-type": "text/javascript"})

    with LiveFetcher(transport=httpx.MockTransport(handle)) as fetcher:
        result = crawl(ROOT, fetcher, 0, 1)
    assert [str(req.url) for req in requests] == [ROOT, ROOT + "pages/code.js"]
    assert all("Cookie" not in req.headers and "Authorization" not in req.headers for req in requests)
    assert result.edges[0]["to"] == ROOT + "pages/catalog"
    page = result.pages[0]
    assert [(r.kind, httpx.URL(r.url).path) for r in page.resources] == [
        ("image", "/pages/hero.png"), ("image", "/pages/hero-2x.png"), ("script", "/pages/code.js")
    ]
    assert page.resources[0].response is None


def test_cache_replay_preserves_raw_bytes_and_repairs_torn_body(tmp_path):
    raw = bytes(range(256))
    source = StubFetcher({ROOT: Response(ROOT, 200, {"Content-Type": "image/png"}, raw)})
    first = CachedFetcher(source, tmp_path).fetch(ROOT)
    body, = (tmp_path / "bodies").iterdir()
    assert body.read_bytes() == raw
    assert CachedFetcher(StubFetcher({}), tmp_path).fetch(ROOT) == first
    body.write_bytes(b"partial write")
    assert CachedFetcher(source, tmp_path).fetch(ROOT).body == raw
    assert source.requests == [ROOT, ROOT]
    assert body.read_bytes() == raw


def test_recorded_responses_are_attached_only_to_the_observed_page():
    source = FixtureFetcher(FIXTURES)
    result = crawl("https://moru.example/", source, 1, 2)
    header_trace, payload = result.pages[0].observations[0]
    assert "Authorization" in header_trace["request_header_names"]
    assert payload.headers["content-type"].startswith("application/json")
    assert not result.pages[1].observations
    with pytest.raises(FetchError):
        source.fetch("https://not-recorded.example/")


def test_stream_limit_reports_collection_failure():
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=b"x" * 33))
    with LiveFetcher(transport=transport, max_bytes=32) as fetcher:
        result = crawl(ROOT, fetcher, 0, 1)
    assert result.pages == []
    assert "32" in result.errors[0]["reason"]


@pytest.mark.parametrize(("value", "expected"), [
    ("HTTPS://EXAMPLE.TEST:443/a#here", ROOT + "a"), ("../a?x=1#here", ROOT + "a?x=1"),
    ("//[::1]:443/a", "https://[::1]/a"), ("mailto:user@example.test", None),
    ("https://account:pass@example.test/a", None), ("https://example.test:bad/", None)
])
def test_http_url_normalization(value, expected):
    assert normalize_url(value, ROOT + "section/page") == expected


def test_seed_upgrade_to_www_establishes_navigation_scope():
    entrance = "http://example.test/"
    canonical = "https://www.example.test/"
    source = StubFetcher({
        entrance: Response(entrance, 301, {"location": canonical}, b""),
        canonical: '<a href="/go">다음 화면</a><a href="http://example.test/old">이전 호스트</a>',
        canonical + "go": Response(canonical + "go", 302, {"location": "/latest"}, b""),
        canonical + "latest": "<h1>도착</h1>",
    })
    result = crawl(entrance, source, 1, 2)
    assert [p.response.url for p in result.pages] == [canonical, canonical + "latest"]
    assert result.pages[-1].path == [canonical, canonical + "latest"]
    assert len(result.edges) == 1
    assert result.edges[0]["to"] == canonical + "latest"
    assert "HTTP 302" in result.edges[0]["evidence"][-1]["observation"]


def test_invalid_httpx_url_and_malformed_fixture_manifest(tmp_path):
    with LiveFetcher(transport=httpx.MockTransport(lambda _: httpx.Response(200))) as fetcher:
        with pytest.raises(FetchError):
            fetcher.fetch("https://example.test/" + "x" * 100000)
    (tmp_path / "manifest.json").write_text("null")
    with pytest.raises(ValueError, match="manifest.json"):
        FixtureFetcher(tmp_path)


def test_content_type_mismatch_does_not_become_script_evidence():
    url = ROOT + "app.js"
    fetcher = StubFetcher({
        ROOT: '<script src="app.js"></script>',
        url: Response(url, 200, {"content-type": "text/html"}, b"<h1>Fallback</h1>"),
    })
    result = crawl(ROOT, fetcher, 0, 1)
    assert result.pages[0].resources[0].response is None
    assert "text/html" in result.errors[0]["reason"]
