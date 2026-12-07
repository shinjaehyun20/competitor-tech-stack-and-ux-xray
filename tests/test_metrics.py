from bs4 import BeautifulSoup
import pytest

from xray.metrics import analyze_accessibility, analyze_performance
from xray.model import Page, Resource, Response


URL = "https://shop.example/"


def make_page(markup, resources=()):
    response = Response(URL, 200, {"content-type": "text/html"}, markup.encode())
    return Page(response, BeautifulSoup(markup, "html.parser"), list(resources), 0, [URL])


def test_partial_resource_coverage_has_exact_byte_subtotal():
    stylesheet = Response(URL + "main.css", 200, {}, b"body {}")
    picture = Resource("https://media.example/banner.avif", "image")
    page = make_page("<h1>상점</h1>", [Resource(stylesheet.url, "style", stylesheet), picture])
    result = analyze_performance(page)
    assert result["resource_count"]["value"] == 2
    assert result["known_bytes"]["value"] == len(page.response.body) + len(stylesheet.body)
    assert result["unknown_size_count"]["value"] == 1
    assert picture.url in [e["source"] for e in result["unknown_size_count"]["evidence"]]
    assert result["domain_count"]["value"] == 2


def test_empty_document_still_has_a_host_and_known_body():
    result = analyze_performance(make_page(""))
    assert {key: item["value"] for key, item in result.items()} == {
        "resource_count": 0, "known_bytes": 0, "unknown_size_count": 0, "domain_count": 1
    }
    assert all(item["evidence"] and item["limitation"] for item in result.values())


def test_alt_and_associated_labels_include_aria_and_decorative_images():
    page = make_page("""
    <img src="missing.jpg"><img alt=""><img alt="매장">
    <label for="q">검색</label><input id="q">
    <label>카테고리<select><option>전체</option></select></label>
    <input aria-label="전화"><span id="description">주소</span>
    <textarea aria-labelledby="unknown description"></textarea>
    <input placeholder="우편번호"><input aria-labelledby="wrong">
    <label><select><option>옵션은 라벨이 아님</option></select></label>
    <input type="hidden"><input type="submit"><section hidden><textarea></textarea></section>
    """)
    result = analyze_accessibility(page)
    assert result["missing_alt"]["value"] == 1
    assert result["missing_label"]["value"] == 3
    assert any("missing.jpg" in entry["observation"] for entry in result["missing_alt"]["evidence"])


@pytest.mark.parametrize(("markup", "issues", "levels"), [
    ("<p>본문</p>", 1, []),
    ("<h2>본문</h2>", 2, [2]),
    ("<h1>책장</h1><h3>장르</h3><h2>선정작</h2><h1>작가</h1>", 2, [1, 3, 2, 1]),
    ("<h1>매장</h1><h2>식당</h2><h3>식단</h3><h2>서점</h2>", 0, [1, 2, 3, 2]),
])
def test_heading_rules_record_dom_order_and_issues(markup, issues, levels):
    result = analyze_accessibility(make_page(markup))
    assert result["heading_issues"]["value"] == issues
    assert [h["level"] for h in result["headings"]["value"]] == levels


def test_contrast_only_for_explicit_opaque_pairs_and_includes_stylesheet_sources():
    css = b".card { color: black !important; color: gray; background: white }"
    stylesheet = Response(URL + "styles.css", 200, {}, css)
    page = make_page("""
    <style>.hint{color: #777; background-color: #fff}
    @media print { span {color:#000;background:#fff} }</style>
    <p style="color: rgb(255, 255, 255); background: navy">파랑</p>
    <p style="color: var(--fg); background:white">변수</p>
    <p style="color: currentColor; background: #000">상속</p>
    <p style="color: red; background: rgba(0,0,0,.3)">투명</p>
    <p style="color: red; background-color: white; background-image:url(photo.jpg)">사진</p>
    <span style="color:#000">배경 미상</span>
    """, [Resource(stylesheet.url, "style", stylesheet)])
    result = analyze_accessibility(page)["contrast"]
    assert [item["ratio"] for item in result["value"]] == [16.01, 4.48, 21.0]
    assert result["evidence"][-1]["source"] == stylesheet.url


def test_missing_css_does_not_generate_default_contrast():
    result = analyze_accessibility(make_page("<p>본문</p>"))["contrast"]
    assert result["value"] == []
    assert "0개" in result["evidence"][0]["observation"]


def test_malformed_and_out_of_range_css_keep_contrast_bounded():
    result = analyze_accessibility(make_page("""
    <p style="broken; color:;background-color:white">무효</p>
    <p style="color:rgb(no);background-color:black">무효</p>
    <p style="color:white;background:linear-gradient(white, black);background-color:black">배경 이미지</p>
    <p style="color:rgb(-10,-1,-5);background:rgb(310,290,280)">범위 밖 채널</p>
    """))["contrast"]["value"]
    assert [pair["ratio"] for pair in result] == [21.0]
