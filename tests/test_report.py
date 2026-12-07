"""Target-controlled text stays data and every displayed citation resolves."""

import json
from pathlib import Path

from bs4 import BeautifulSoup

from xray.fetchers import FixtureFetcher
from xray.pipeline import build_report
from xray.report import write_reports


def test_untrusted_text_and_internal_evidence_links(tmp_path):
    url = "https://duru.example/"
    report = build_report([url], FixtureFetcher(Path(__file__).parent / "fixtures"), depth=0)
    page = report["sites"][0]["pages"][0]
    text = '<img src="invalid" onerror="alert(1)"> | [외부 이동](https://outside.example/)'
    page["title"] = text
    page["frontend"]["meta_tags"]["evidence"][0]["observation"] = text

    write_reports(report, tmp_path)
    html = BeautifulSoup((tmp_path / "report.html").read_text(encoding="utf-8"), "html.parser")
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert text in html.get_text() and not html.select("img, script, [onerror]")
    assert '<img src=' not in md and r'\[외부 이동\]' in md and r'\|' in md
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8")) == report

    links = html.select("a[href]")
    assert any(link["href"].startswith("#e-") for link in links)
    for link in links:
        anchor = link["href"]
        assert anchor.startswith("#") and html.find(id=anchor[1:])
    ids = [element["id"] for element in html.select("[id]")]
    assert len(ids) == len(set(ids))
