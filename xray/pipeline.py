"""주입한 수집기로 사이트별 분석과 동일 기준의 비교표를 만든다."""

from __future__ import annotations

from .collector import crawl
from .metrics import analyze_accessibility, analyze_performance
from .model import Crawl, Page, evidence, metric, validate_report
from .stack import analyze_backend, analyze_frontend


def _page_result(page: Page) -> dict:
    title = page.soup.title
    return {
        "url": page.response.url,
        "title": title.get_text(" ", strip=True) if title else "",
        "depth": page.depth,
        "path": page.path,
        "frontend": analyze_frontend(page),
        "backend": analyze_backend(page),
        "performance": analyze_performance(page),
        "accessibility": analyze_accessibility(page),
    }


def _flow(result: Crawl) -> dict:
    nodes = [page.response.url for page in result.pages]
    paths = [page.path for page in result.pages]
    scope = [evidence(result.root, f"수집된 HTML 문서 {len(nodes)}개, 발견한 내부 링크 관계 {len(result.edges)}개")]
    return {
        "nodes": metric(nodes, [
            evidence(p.response.url, f"HTTP {p.response.status} · 탐색 깊이 {p.depth}") for p in result.pages
        ] or scope, "수집 한도 안에서 실제로 읽은 HTML 화면만 포함합니다."),
        "edges": metric(result.edges, scope, "HTML 링크 기준입니다. 수집 경계 밖 목적지도 포함하며 클릭 이벤트로 이동하는 화면은 빠질 수 있습니다."),
        "entry_paths": metric(paths, [
            evidence(p.response.url, " → ".join(p.path)) for p in result.pages
        ] or scope, "너비 우선 탐색으로 최초 발견한 경로입니다. 실제 사용자 이동 순서나 방문 빈도는 알 수 없습니다."),
    }


# 화면 수는 탐색 전체 기준이고 나머지 비교 행은 각 입력의 진입 화면 기준이다.
ENTRY_METRICS = (
    ("frontend", "frameworks", "프레임워크 후보"),
    ("frontend", "bundlers", "번들러 후보"),
    ("frontend", "libraries", "라이브러리 후보"),
    ("frontend", "script_assets", "스크립트 자산 수"),
    ("frontend", "style_assets", "스타일 자산 수"),
    ("frontend", "image_formats", "이미지 포맷 후보"),
    ("frontend", "breakpoints", "반응형 분기점"),
    ("backend", "endpoints", "API 호출 패턴 수"),
    ("backend", "auth_headers", "인증 헤더 이름"),
    ("backend", "response_schemas", "관측된 응답 스키마 유형 수"),
    ("backend", "server_headers", "서버·CDN 응답 헤더"),
    ("performance", "resource_count", "참조 리소스 수"),
    ("performance", "domain_count", "요청 후보 도메인 수"),
    ("performance", "known_bytes", "크기 확인분 합계 (B)"),
    ("performance", "unknown_size_count", "크기 미확인 리소스 수"),
    ("accessibility", "missing_alt", "alt 누락 수"),
    ("accessibility", "missing_label", "라벨 누락 수"),
    ("accessibility", "heading_issues", "제목 계층 점검 건수"),
    ("accessibility", "contrast", "명시된 색상 쌍의 최소 대비율"),
)


def _entry_value(site: dict, group: str, key: str) -> dict:
    if not site["pages"]:
        return metric(None, site["flow"]["nodes"]["evidence"], "진입 화면을 수집하지 못해 비교할 수 없습니다.")
    item = site["pages"][0][group][key]
    if key == "contrast":
        lowest = min((v["ratio"] for v in item["value"]), default=None)
        return metric(lowest, item["evidence"], item["limitation"])
    if key == "endpoints":
        patterns = {(v["method"], v["pattern"]) for v in item["value"]}
        return metric(len(patterns), item["evidence"],
                      "메서드와 URL 패턴이 같으면 호출식과 요청 기록을 한 번만 셉니다. " + item["limitation"])
    if key == "response_schemas":
        return metric(len(item["value"]), item["evidence"],
                      "요청 패턴·응답 상태·관측 스키마가 같은 기록은 한 번만 셉니다. " + item["limitation"])
    return item


def _insights(sites: list[dict]) -> list[dict]:
    insights = []
    checks = (
        ("missing_alt", "alt 속성이 없는 이미지의 용도를 확인해 설명을 작성하거나 장식 이미지로 표시하세요."),
        ("missing_label", "이름이 확인되지 않은 폼 컨트롤에 화면의 라벨을 연결하세요."),
        ("heading_issues", "표시된 제목을 DOM 순서로 읽어 문서 제목과 하위 단계의 관계를 점검하세요."),
    )
    for site in sites:
        for key, action in checks:
            affected = [(p["url"], p["accessibility"][key]["value"]) for p in site["pages"]
                        if p["accessibility"][key]["value"]]
            if affected:
                total = sum(count for _, count in affected)
                insights.append(metric(
                    f"{site['root']}의 {len(affected)}개 화면에서 {total}건을 확인했습니다. {action}",
                    [evidence(url, f"{key} = {count}") for url, count in affected],
                    "방문한 페이지별 건수입니다. 공통 템플릿의 같은 요소가 여러 화면에 나타날 수 있습니다.",
                ))
        if site["pages"]:
            page = site["pages"][0]
            unknown = page["performance"]["unknown_size_count"]
            if unknown["value"]:
                insights.append(metric(
                    f"{page['url']}의 리소스 {unknown['value']}개는 크기가 비어 있습니다. 전송량을 비교하려면 이 응답의 크기를 추가로 측정하세요.",
                    unknown["evidence"], unknown["limitation"],
                ))

    measured = [s for s in sites if s["pages"]]
    if len(measured) >= 2:
        # Entry pages have the same crawl depth even when the sites have different navigation breadth.
        for section, key, unit, action in (
            ("accessibility", "missing_alt", "alt 누락", "이미지 용도와 대체 텍스트 작성 방식을 비교하세요."),
            ("performance", "resource_count", "참조 리소스", "첫 화면에 꼭 필요한 자산과 지연 로딩할 수 있는 자산을 비교하세요."),
        ):
            ordered = sorted(measured, key=lambda site: site["pages"][0][section][key]["value"])
            low, high = ordered[0]["pages"][0], ordered[-1]["pages"][0]
            lo, hi = low[section][key]["value"], high[section][key]["value"]
            if hi > lo:
                insights.append(metric(
                    f"{high['url']} 진입 화면의 {unit} 수는 {hi}개, {low['url']}는 {lo}개입니다. {action}",
                    [evidence(page["url"], f"{unit} {page[section][key]['value']}개") for page in (high, low)],
                    "각 진입 화면의 초기 HTML을 비교합니다. 화면별 콘텐츠 양과 역할이 다를 수 있습니다.",
                ))
    return insights


def _comparison(sites: list[dict]) -> dict:
    counts = [metric(len(s["pages"]), s["flow"]["nodes"]["evidence"], s["flow"]["nodes"]["limitation"]) for s in sites]
    rows = [dict(key="pages", label="수집한 화면 수 (전체)", values=counts)]
    for group, key, label in ENTRY_METRICS:
        rows.append({"key": key, "label": f"{label} (진입 화면)", "values": [_entry_value(s, group, key) for s in sites]})
    return {"rows": rows, "insights": _insights(sites)}


def build_report(urls, fetcher, *, depth: int = 2, max_pages: int = 20, mode: str = "fixture") -> dict:
    if depth < 0 or max_pages <= 0:
        raise ValueError("depth는 0 이상, max_pages는 1 이상이어야 합니다.")
    sites = []
    for root in dict.fromkeys(urls):
        collected = crawl(root, fetcher, depth=depth, max_pages=max_pages)
        sites.append({
            "root": collected.root,
            "pages": [_page_result(page) for page in collected.pages],
            "flow": _flow(collected),
            "errors": collected.errors,
        })
    report = {
        "schema_version": "1.0", "mode": mode, "settings": {"depth": depth, "max_pages": max_pages},
        "sites": sites, "comparison": _comparison(sites),
    }
    validate_report(report)
    return report
