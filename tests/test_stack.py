import json
from pathlib import Path

from bs4 import BeautifulSoup

from xray.collector import crawl
from xray.fetchers import FixtureFetcher
from xray.model import Page, Resource, Response
from xray.stack import analyze_backend, analyze_frontend


def document(html):
    url = "https://store.example/shop/"
    return Page(Response(url, 200, {}, html.encode()), BeautifulSoup(html, "html.parser"), [], 0, [url])


def fixture_page(host):
    fetcher = FixtureFetcher(Path(__file__).parent / "fixtures")
    return crawl(f"https://{host}.example/", fetcher, depth=0, max_pages=1).pages[0]


def test_stack_markers_and_assets_link_to_their_source():
    result = analyze_frontend(fixture_page("moru"))
    assert "Next.js" in result["frameworks"]["value"]
    assert "webpack" in result["bundlers"]["value"]
    assert any(e["source"].endswith("/catalog.js") and "webpackChunk_N_E" in e["observation"]
               for e in result["bundlers"]["evidence"])
    headers = analyze_backend(fixture_page("moru"))["auth_headers"]["evidence"]
    assert any(e["source"].endswith("/catalog.js") and "Authorization" in e["observation"] for e in headers)
    assert result["script_assets"]["value"] == result["style_assets"]["value"] == 1
    assert result["image_formats"]["value"] == ["webp", "jpeg"]
    assert any(tag["name"] == "viewport" for tag in result["meta_tags"]["value"])
    assert result["breakpoints"]["value"]
    assert any(e["source"].endswith("/shelf.css") for e in result["breakpoints"]["evidence"])


def test_candidates_use_asset_or_runtime_signals_and_css_media():
    page = document("""
        <a href="/jquery.min.js">jQuery docs</a><p>Next.js, Vue and webpack</p>
        <style>@layer base { @media (48rem <= width < 70rem) { main { width: 50%; } } }
            /* @media (max-width: 1px) {} */</style>
        <meta name="custom-session" content="never-show">
        <script type="application/json">{"text":"Vue.createApp()"}</script>
    """)
    page.resources.append(Resource("https://cdn.example/bootstrap.min.js", "script"))
    result = analyze_frontend(page)
    assert result["libraries"]["value"] == ["Bootstrap"]
    assert result["frameworks"]["value"] == result["bundlers"]["value"] == []
    assert result["breakpoints"]["value"] == ["(48rem <= width < 70rem)"]
    assert "never-show" not in json.dumps(result)


def test_fetch_xhr_patterns_without_string_comment_or_unrelated_method_matches():
    page = document("""
      <base href="/v2/">
      <script>
        /* fetch('/pretend'); */ const source = "fetch('/also-pretend')";
        dialog.open('GET', '/unrelated');
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "orders/" + orderId);
        xhr.setRequestHeader("x-api-key", "NEVER_DISCLOSE");
        window.fetch(`items/${page}?cursor=NEVER_DISCLOSE`, {
          headers: {"Authorization": "Bearer NEVER_DISCLOSE"}, method: 'patch'
        });
        fetch(dynamicUrl);
      </script>
    """)
    result = analyze_backend(page)
    assert result["endpoints"]["value"] == [
        {"transport": "XHR", "method": "POST", "pattern": "https://store.example/v2/orders/{param}"},
        {"transport": "fetch", "method": "PATCH", "pattern": "https://store.example/v2/items/{param}?cursor={value}"},
    ]
    assert set(result["auth_headers"]["value"]) == {"X-API-Key", "Authorization"}
    assert result["response_schemas"]["value"] == []
    assert "NEVER_DISCLOSE" not in json.dumps(result)


def test_recorded_response_shape_uses_only_observed_json_fields():
    page = document('<script>fetch("/items").then(r => r.json()).then(x => x.unseen)</script>')
    url = "https://store.example/items?session=NEVER_DISCLOSE"
    req = {"url": url, "method": "GET", "request_header_names": ["Authorization"]}
    body = json.dumps({"rows": [True, 11, None], "name": "NEVER_DISCLOSE"}).encode()
    page.observations.append((req, Response(url, 200, {"Content-Type": "application/vnd.shop+json"}, body)))
    result = analyze_backend(page)
    structure = result["response_schemas"]["value"][0]["schema"]
    assert structure["properties"] == {
        "rows": {"type": "array", "items": {"anyOf": [{"type": "boolean"}, {"type": "integer"}, {"type": "null"}]}},
        "name": {"type": "string"},
    }
    assert "NEVER_DISCLOSE" not in json.dumps(result)
    assert result["auth_headers"]["value"] == ["Authorization"]
    assert result["response_schemas"]["evidence"][0]["source"].endswith("?session={value}")


def test_fixture_xhr_and_headers_without_recorded_json():
    page = fixture_page("duru")
    assert analyze_frontend(page)["frameworks"]["value"] == ["Vue"]
    result = analyze_backend(page)
    assert result["endpoints"]["value"] == [
        {"transport": "XHR", "method": "GET", "pattern": "https://duru.example/api/events?period={value}"}
    ]
    assert result["response_schemas"]["value"] == []
    assert result["server_headers"]["value"] == {"server": "nginx"}

def test_malformed_base_falls_back_to_the_document_url():
    page = document('<base href="http://["><script>fetch("products")</script>')
    endpoint = analyze_backend(page)["endpoints"]["value"][0]
    assert endpoint["pattern"] == "https://store.example/shop/products"


def test_recovery_from_broken_script_without_fabricating_endpoints():
    page = document("""<script>fetch('/real'); const = new XMLHttpRequest();
                      fetch('/x', {x: !!! }); dialog..setRequestHeader(</script>""")
    values = analyze_backend(page)["endpoints"]["value"]
    assert [v["pattern"] for v in values] == ["https://store.example/real"]
