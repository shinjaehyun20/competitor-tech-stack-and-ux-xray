"""기록된 HTTP 응답부터 사용자가 읽는 세 파일까지 이어지는 오프라인 계약."""

import json
import socket
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup

from xray.cli import main
from xray.fetchers import FixtureFetcher, LiveFetcher
from xray.model import validate_report
from xray.pipeline import build_report
from xray.report import write_reports


FIXTURES = Path(__file__).parent / "fixtures"
MORU = "https://moru.example/"
DURU = "https://duru.example/"
UNKNOWN = "https://missing.example/"


@pytest.fixture(autouse=True)
def disable_network(monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("오프라인 테스트에서 네트워크에 접근했습니다.")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unexpected_request)
    monkeypatch.setattr(socket, "getaddrinfo", unexpected_request)
    monkeypatch.setattr(socket.socket, "connect", unexpected_request)


@pytest.fixture
def report():
    return build_report([MORU, DURU], FixtureFetcher(FIXTURES), depth=2, max_pages=20)


def test_snapshot_analysis_survives_all_three_formats(report, tmp_path):
    write_reports(report, tmp_path)
    raw = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert raw == report
    validate_report(raw)
    assert raw["schema_version"] == "1.0" and raw["mode"] == "fixture"
    assert [s["root"] for s in raw["sites"]] == [MORU, DURU]

    moru, duru = raw["sites"]
    home = moru["pages"][0]
    book_api = home["backend"]["response_schemas"]["value"]
    assert any("/api/books" in schema["endpoint"] for schema in book_api)
    assert duru["pages"][0]["backend"]["response_schemas"]["value"] == []
    assert home["accessibility"]["missing_alt"]["value"] == 1
    assert home["accessibility"]["missing_label"]["value"] == 1
    assert home["performance"]["unknown_size_count"]["value"] == 1
    assert [MORU, MORU + "books", MORU + "books/harbor"] in moru["flow"]["entry_paths"]["value"]
    assert MORU + "writers/han" not in moru["flow"]["nodes"]["value"]

    inventory = json.loads((FIXTURES / "resources.json").read_text(encoding="utf-8"))
    for site in raw["sites"]:
        for page in site["pages"]:
            resources = page["performance"]["resource_count"]
            expected = inventory[page["url"]]
            assert resources["value"] == len(expected)
            assert set(expected) <= {entry["source"] for entry in resources["evidence"]}

    rows = raw["comparison"]["rows"]
    assert rows and all(len(row["values"]) == 2 for row in rows)
    assert raw["comparison"]["insights"]
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    html = BeautifulSoup((tmp_path / "report.html").read_bytes(), "html.parser", from_encoding="utf-8")
    assert html.html["lang"] == "ko" and html.h1
    comparison_section = html.find("h2", string="벤치마킹 비교")
    assert comparison_section
    headers = [tag.get_text(strip=True) for tag in comparison_section.find_next("table").select("thead th")]
    assert [header for header in headers if header in (MORU, DURU)] == [MORU, DURU]
    assert any(line.startswith("|") and MORU in line and DURU in line for line in md.splitlines())
    assert {tag["href"][1:] for tag in html.select("a.ref")} <= {
        tag["id"] for tag in html.select("[id]")
    }
    text_versions = [md, html.get_text(" ", strip=True)]
    for visible in text_versions:
        for text in (MORU, DURU, home["title"], "근거", "한계", "비교", "/api/books"):
            assert text in visible
        resources = home["performance"]["resource_count"]
        assert resources["limitation"] in visible
        assert resources["evidence"][0]["observation"] in visible


def test_default_cli_is_offline_bounded_and_reproducible(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = ["run", str(FIXTURES / "urls.txt"), "--depth", "0", "--max-pages", "1"]
    outputs = [tmp_path / "first", tmp_path / "second"]
    for output in outputs:
        assert main([*args, "-o", str(output)]) == 0
    for filename in ("report.json", "report.html", "report.md"):
        assert (outputs[0] / filename).read_bytes() == (outputs[1] / filename).read_bytes()
    raw = json.loads((outputs[0] / "report.json").read_text())
    assert raw["settings"]["depth"] == 0 and raw["settings"]["max_pages"] == 1
    for site in raw["sites"]:
        assert len(site["pages"]) == 1
        assert site["pages"][0]["url"] == site["root"]


def test_partial_batch_preserves_order_and_explains_missing_seed(tmp_path):
    assert main(["run", UNKNOWN, DURU, "--depth", "0", "-o", str(tmp_path)]) == 1
    raw = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    missing, found = raw["sites"]
    assert missing["root"] == UNKNOWN and missing["pages"] == []
    assert missing["errors"] and missing["errors"][0]["evidence"]
    assert found["pages"][0]["url"] == DURU
    assert (tmp_path / "report.md").is_file() and (tmp_path / "report.html").is_file()
    validate_report(raw)


@pytest.mark.parametrize(
    "path",
    [
        ("sites", 0, "pages", 0, "frontend", "frameworks"),
        ("sites", 0, "pages", 0, "backend", "endpoints"),
        ("sites", 0, "pages", 0, "performance", "known_bytes"),
        ("sites", 0, "pages", 0, "accessibility", "missing_label"),
        ("sites", 0, "flow", "entry_paths"),
        ("sites", 0, "flow", "edges", "value", 0),
        ("comparison", "rows", 0, "values", 1),
        ("comparison", "insights", 0),
    ],
)
def test_missing_evidence_cannot_be_published(report, path, tmp_path):
    invalid = deepcopy(report)
    item = invalid
    for field in path:
        item = item[field]
    del item["evidence"]

    with pytest.raises(ValueError, match="evidence"):
        write_reports(invalid, tmp_path)
    assert not list(tmp_path.iterdir())


def test_live_cli_replays_cached_raw_data_and_can_bypass_without_overwriting(tmp_path, monkeypatch):
    root = "https://mock.example/"
    asset = root + "main.js"
    version = 1
    requested = []

    def serve(request):
        requested.append(str(request.url))
        if str(request.url) == asset:
            return httpx.Response(200, text='fetch("/api/observed");', headers={"Content-Type": "text/javascript"})
        assert str(request.url) == root
        return httpx.Response(
            200, headers={"Content-Type": "text/html; charset=utf-8", "Server": "test-server", "CF-Cache-Status": "HIT"},
            text=f"<title>표본 {version}</title><h1>첫 화면</h1><script src='/main.js'></script>",
        )

    monkeypatch.setattr("xray.cli.LiveFetcher", lambda: LiveFetcher(transport=httpx.MockTransport(serve)))
    output = tmp_path / "report"
    args = ["run", root, "--live", "--depth", "0", "--cache-dir", str(tmp_path / "cache"), "-o", str(output)]

    def run(*more):
        requested.clear()
        assert main([*args, *more]) == 0
        report = json.loads((output / "report.json").read_text(encoding="utf-8"))
        assert report["mode"] == "live"
        return report["sites"][0]["pages"][0]

    initial = run()
    assert requested == [root, asset]
    assert initial["backend"]["endpoints"]["value"]
    assert initial["backend"]["response_schemas"]["value"] == []
    version = 2
    assert run() == initial and not requested
    assert run("--no-network-cache")["title"] == "표본 2" and requested == [root, asset]
    assert run()["title"] == "표본 1" and not requested


@pytest.mark.parametrize("section,key", [
    ("frontend", "meta_tags"),
    ("backend", "response_schemas"),
    ("performance", "known_bytes"),
    ("accessibility", "heading_issues"),
])
def test_report_requires_all_analysis_sections_and_metrics(report, section, key):
    del report["sites"][0]["pages"][0][section][key]
    with pytest.raises(ValueError, match=section):
        validate_report(report)
