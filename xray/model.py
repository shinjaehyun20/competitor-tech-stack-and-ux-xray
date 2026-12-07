"""수집 응답과 관측 근거를 공유하는 데이터 모델."""

from __future__ import annotations

from dataclasses import dataclass, field
from email.message import Message
from typing import Any

from bs4 import BeautifulSoup, UnicodeDammit


@dataclass
class Response:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes

    def __post_init__(self) -> None:
        self.headers = dict(sorted((k.lower(), v) for k, v in self.headers.items()))

    @property
    def text(self) -> str:
        header = Message()
        header["content-type"] = self.headers.get("content-type", "")
        encoding = header.get_content_charset()
        try:
            return self.body.decode(encoding or "utf-8-sig")
        except (LookupError, UnicodeDecodeError):
            return UnicodeDammit(self.body, is_html=True).unicode_markup or ""


@dataclass
class Resource:
    url: str
    kind: str
    response: Response | None = None


@dataclass
class Page:
    response: Response
    soup: BeautifulSoup
    resources: list[Resource]
    depth: int
    path: list[str]
    observations: list[tuple[dict, Response]] = field(default_factory=list)


@dataclass
class Crawl:
    root: str
    pages: list[Page]
    edges: list[dict]
    errors: list[dict]


Metric = dict[str, Any]


def evidence(source: str, observation: str) -> dict[str, str]:
    return {"source": source, "observation": observation}


def metric(value: Any, evidence: list[dict], limitation: str) -> Metric:
    return {"value": value, "evidence": evidence, "limitation": limitation}


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_evidence(item: dict, path: str) -> None:
    entries = item.get("evidence")
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{path}.evidence: 한 개 이상의 관측 근거가 필요합니다.")
    for entry in entries:
        if not isinstance(entry, dict) or not all(_text(entry.get(k)) for k in ("source", "observation")):
            raise ValueError(f"{path}.evidence: 출처와 관측 내용이 필요합니다.")


def _check_metric(item: dict, path: str) -> None:
    if not isinstance(item, dict) or "value" not in item or not _text(item.get("limitation")):
        raise ValueError(f"{path}: 지표 값과 한계가 필요합니다.")
    _check_evidence(item, path)


_REQUIRED_METRICS = {
    "frontend": {"frameworks", "bundlers", "libraries", "meta_tags", "script_assets", "style_assets",
                 "image_formats", "breakpoints"},
    "backend": {"endpoints", "auth_headers", "response_schemas", "server_headers"},
    "performance": {"resource_count", "known_bytes", "unknown_size_count", "domain_count"},
    "accessibility": {"missing_alt", "missing_label", "heading_issues", "headings", "contrast"},
}


def validate_report(report: dict) -> None:
    """출력 경계에서 페이지·그래프·비교·시사점 전체의 근거 계약을 검사한다."""
    if report.get("schema_version") != "1.0" or report.get("mode") not in ("fixture", "live"):
        raise ValueError("알 수 없는 리포트 버전 또는 수집 모드입니다.")
    settings = report.get("settings", {})
    if not (isinstance(settings.get("depth"), int) and settings["depth"] >= 0
            and isinstance(settings.get("max_pages"), int) and settings["max_pages"] > 0):
        raise ValueError("수집 범위 설정이 필요합니다.")
    sites = report.get("sites")
    if not isinstance(sites, list) or not sites:
        raise ValueError("하나 이상의 분석 대상이 필요합니다.")
    for site in sites:
        if not _text(site.get("root")) or not isinstance(site.get("pages"), list):
            raise ValueError("분석 대상 URL과 페이지 목록이 필요합니다.")
        for page in site["pages"]:
            if (not _text(page.get("url")) or not isinstance(page.get("title"), str)
                    or not isinstance(page.get("depth"), int) or not isinstance(page.get("path"), list)):
                raise ValueError("페이지 주소·제목·깊이·진입 경로가 필요합니다.")
            for section, required in _REQUIRED_METRICS.items():
                group = page.get(section)
                if not isinstance(group, dict) or not required.issubset(group):
                    raise ValueError(f"{section}: 분석 항목이 필요합니다.")
                for key, item in group.items():
                    _check_metric(item, f"{section}.{key}")
        for key in ("nodes", "edges", "entry_paths"):
            item = site.get("flow", {}).get(key)
            _check_metric(item, f"flow.{key}")
            if not isinstance(item["value"], list):
                raise ValueError(f"flow.{key}: 목록이 필요합니다.")
        for edge in site["flow"]["edges"]["value"]:
            if not all(isinstance(edge.get(k), str) for k in ("from", "to", "label")):
                raise ValueError("화면 연결에는 출발·도착 URL과 링크 문구가 필요합니다.")
            _check_evidence(edge, "flow.edges")
        for error in site["errors"]:
            _check_evidence(error, "errors")
    comparison = report.get("comparison", {})
    if not isinstance(comparison.get("rows"), list) or not isinstance(comparison.get("insights"), list):
        raise ValueError("비교 행과 시사점 목록이 필요합니다.")
    for row in comparison["rows"]:
        if not _text(row.get("key")) or not _text(row.get("label")):
            raise ValueError("비교 행 이름이 필요합니다.")
        if not isinstance(row.get("values"), list) or len(row["values"]) != len(sites):
            raise ValueError("대상 수와 비교 열 수가 다릅니다.")
        for item in row["values"]:
            _check_metric(item, f"comparison.{row['key']}")
    for item in comparison["insights"]:
        _check_metric(item, "comparison.insights")
