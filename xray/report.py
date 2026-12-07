"""Render one validated observation set to Korean, self-contained reports."""

import json
import os
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from . import metrics, stack
from .model import validate_report


_GROUPS = {
    "frontend": "프론트엔드 스택",
    "backend": "백엔드·API 구조",
    "performance": "리소스·성능 추정",
    "accessibility": "접근성 점검",
}
_FIELDS = {
    "method": "메서드", "pattern": "경로 패턴", "transport": "호출 방식",
    "endpoint": "요청 경로", "schema": "응답 구조", "name": "이름", "content": "내용",
    "level": "제목 수준", "text": "텍스트", "element": "요소",
    "foreground": "전경색", "background": "배경색", "ratio": "대비율",
}
_CSS = """
:root {color-scheme:light;--ink:#192a31;--muted:#485e64;--line:#c9d5d6;--brand:#056055}
* {box-sizing:border-box}
body {margin:0;background:#f3f6f5;color:var(--ink);font:1rem/1.65 "Inter",system-ui,sans-serif}
main {max-width:86rem;margin:auto;padding:clamp(1rem,4vw,3.5rem);background:#fff;min-height:100vh}
h1,h2,h3,h4 {line-height:1.35;overflow-wrap:anywhere}
h1 {margin:0 0 1rem;font-size:clamp(1.8rem,3.6vw,3rem);letter-spacing:-.04em}
h2 {margin:3rem 0 .6rem;padding-top:.8rem;border-top:3px solid var(--brand)}
h3 {margin:1.8rem 0 .55rem}
h4 {margin:1.3rem 0 .45rem;color:var(--brand)}
a {color:#00584e;text-underline-offset:.16em}
a:focus-visible {outline:3px solid #986000;outline-offset:2px}
nav {display:flex;flex-wrap:wrap;gap:.4rem 1rem;padding:.8rem 0}
.scroll {overflow-x:auto}
table {border-collapse:collapse;font-size:.93rem;width:100%;margin:.3rem 0 .9rem}
th,td {text-align:left;vertical-align:top;padding:.55rem .7rem;border-bottom:1px solid var(--line);
       overflow-wrap:anywhere;min-width:5rem}
thead th {color:#174a45;background:#e6f0ed}
tbody tr:nth-child(even) {background:#f8faf9}
small {display:block;color:var(--muted);margin-top:.3rem;font-size:.85em}
.ref {font-size:.85em;white-space:nowrap;margin-right:.3em}
p {overflow-wrap:anywhere}
[id] {scroll-margin-top:1em}
@media print {body,main {background:white;margin:0;padding:0}nav {display:none}
 .scroll {overflow:visible}th,td {min-width:0;font-size:9pt}h2,h3,h4 {break-after:avoid}}
"""


def _md(text: str) -> str:
    # Input can contain arbitrary page text, including pipes, Markdown links and HTML.
    text = escape(text.replace("\r\n", "\n").replace("\r", "\n"), quote=False)
    return re.sub(r"([\\`*_{}\[\]#|!~])", r"\\\1", text).replace("\n", "<br>")


def _html(text: str) -> str:
    return escape(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _value(value) -> str:
    if value is None:
        return "확인 불가"
    if isinstance(value, bool):
        return "예" if value else "아니요"
    if isinstance(value, list):
        return "\n".join(_value(item) for item in value) or "관측 없음"
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            # Preserve JSON field names, types and nesting in observed response samples.
            shown = json.dumps(item, ensure_ascii=False) if key == "schema" else _value(item)
            parts.append(f"{_FIELDS.get(key, key)} {shown}")
        return " · ".join(parts) or "관측 없음"
    return str(value)


@dataclass(frozen=True)
class Cell:
    text: str = ""
    refs: tuple[int, ...] = ()
    limit: str = ""


class Document:
    """Keep both human-readable formats in the same section and evidence order."""

    def __init__(self):
        self.md = []
        self.html = []
        self.sources: dict[tuple[str, str], int] = {}

    def refs(self, entries: list[dict]) -> tuple[int, ...]:
        return tuple(dict.fromkeys(
            self.sources.setdefault((entry["source"], entry["observation"]), len(self.sources) + 1)
            for entry in entries
        ))

    def metric_cell(self, finding: dict, text: str | None = None) -> Cell:
        display = _value(finding["value"]) if text is None else text
        return Cell(display, self.refs(finding["evidence"]), finding["limitation"])

    def heading(self, level: int, title: str, anchor: str | None = None):
        if anchor:
            self.md.append(f'<a id="{anchor}"></a>\n')
        self.md.append(f'{"#" * level} {_md(title)}\n')
        ident = f' id="{anchor}"' if anchor else ""
        self.html.append(f"<h{level}{ident}>{_html(title)}</h{level}>")

    def paragraph(self, text: str):
        self.md.append(_md(text) + "\n")
        self.html.append(f"<p>{_html(text)}</p>")

    def nav(self, items: list[tuple[str, str]], name: str):
        self.md.append(" · ".join(f"[{_md(label)}](#{anchor})" for anchor, label in items) + "\n")
        links = "".join(f'<a href="#{anchor}">{_html(label)}</a>' for anchor, label in items)
        self.html.append(f'<nav aria-label="{escape(name)}">{links}</nav>')

    def cell(self, cell: Cell | str) -> tuple[str, str]:
        if isinstance(cell, str):
            return _md(cell), _html(cell)
        md, html = _md(cell.text), _html(cell.text)
        if cell.refs:
            md += " " + " ".join(f"[근거 {i}](#e-{i})" for i in cell.refs)
            html += " " + " ".join(
                f'<a class="ref" href="#e-{i}">근거 {i}</a>' for i in cell.refs)
        if cell.limit:
            md += "<br>" + _md("한계 · " + cell.limit)
            html += "<small>" + _html("한계 · " + cell.limit) + "</small>"
        return md.strip(), html.strip()

    def table(self, columns: list[str], rows):
        self.md += ["| " + " | ".join(map(_md, columns)) + " |",
                    "| " + " | ".join("---" for _ in columns) + " |"]
        heads = "".join(f'<th scope="col">{_html(col)}</th>' for col in columns)
        self.html.append(f'<div class="scroll"><table><thead><tr>{heads}</tr></thead><tbody>')
        for row in rows:
            cells = [self.cell(cell) for cell in row]
            self.md.append("| " + " | ".join(md for md, _ in cells) + " |")
            self.html.append("<tr>" + "".join(f"<td>{html}</td>" for _, html in cells) + "</tr>")
        self.md.append("")
        self.html.append("</tbody></table></div>")

    def evidence_index(self):
        self.heading(2, "관측 근거", "evidence")
        for (source, observation), i in self.sources.items():
            self.md.append(f'<a id="e-{i}"></a>\n\n**근거 {i}** · {_md(source)}'
                           f'<br>{_md(observation)}\n')
            self.html.append(f'<p id="e-{i}"><strong>근거 {i}</strong> · {_html(source)}'
                             f'<br>{_html(observation)}</p>')


def _comparison(doc, report):
    comparison = report["comparison"]
    doc.heading(2, "벤치마킹 비교", "comparison")
    columns = ["비교 항목", *(site["root"] for site in report["sites"])]
    rows = []
    for row in comparison["rows"]:
        findings = row["values"]
        limits = {m["limitation"] for m in findings}
        if len(limits) == 1:
            cells = [Cell(_value(m["value"]), doc.refs(m["evidence"])) for m in findings]
            rows.append([Cell(row["label"], limit=limits.pop()), *cells])
        else:
            rows.append([row["label"], *(doc.metric_cell(m) for m in findings)])
    doc.table(columns, rows)
    doc.heading(3, "개선 시사점")
    if comparison["insights"]:
        doc.table(["관측에 따른 검토 사항"], ([doc.metric_cell(m)] for m in comparison["insights"]))
    else:
        doc.paragraph("수집한 범위에서 제시할 개선 시사점이 없습니다.")


def _flow(doc, site):
    flow = site["flow"]
    doc.heading(3, "화면 플로우와 진입 경로")
    doc.table(["항목", "관측값 및 범위"], [
        ["수집 화면", doc.metric_cell(flow["nodes"])],
        ["진입 경로", doc.metric_cell(flow["entry_paths"], "\n".join(
            " → ".join(path) for path in flow["entry_paths"]["value"]) or "관측 없음")],
        ["발견한 화면 연결", doc.metric_cell(flow["edges"], f'{len(flow["edges"]["value"])}개')],
    ])
    if flow["edges"]["value"]:
        doc.table(["출발 화면", "링크 문구", "도착 화면", "근거"], (
            [edge["from"], edge["label"] or "문구 없음", edge["to"], Cell(refs=doc.refs(edge["evidence"]))]
            for edge in flow["edges"]["value"]
        ))


def _site(doc, site, index):
    doc.heading(2, f'대상 {index} · {site["root"]}', f"site-{index}")
    _flow(doc, site)
    if site["errors"]:
        doc.heading(3, "수집 오류")
        doc.table(["요청 주소", "오류와 관측 근거"], (
            [err["url"], Cell(err["reason"], doc.refs(err["evidence"]))] for err in site["errors"]
        ))
    if not site["pages"]:
        doc.paragraph("분석할 수 있는 HTML 화면을 수집하지 못했습니다.")
    labels = {**stack.LABELS, **metrics.LABELS}
    pages = site["pages"]
    if len(pages) > 1:
        doc.nav([(f"site-{index}-page-{i}", p["title"] or p["url"])
                 for i, p in enumerate(pages, start=1)], "화면별 분석")
    for i, page in enumerate(pages, start=1):
        doc.heading(3, page["title"] or page["url"], f"site-{index}-page-{i}")
        doc.paragraph(f'깊이 {page["depth"]} · {page["url"]}')
        for group, title in _GROUPS.items():
            doc.heading(4, title)
            doc.table(["분석 항목", "관측값·근거·한계"], (
                [labels.get(key, key), doc.metric_cell(finding)]
                for key, finding in page[group].items()
            ))


def write_reports(report: dict, output: Path) -> None:
    """Validate, then write matching UTF-8 Markdown, HTML and JSON files."""
    validate_report(report)
    doc = Document()
    title = "기술·UX 벤치마킹 리포트"
    doc.heading(1, title)
    mode = "오프라인 픽스처" if report["mode"] == "fixture" else "실사이트 수집"
    settings = report["settings"]
    doc.paragraph(f'{mode} · 대상 {len(report["sites"])}개 · 최대 깊이 {settings["depth"]} · '
                  f'대상당 최대 {settings["max_pages"]}페이지')
    site_links = [(f"site-{i}", s["root"]) for i, s in enumerate(report["sites"], start=1)]
    doc.nav([("comparison", "비교표"), *site_links, ("evidence", "관측 근거")], "리포트 목차")
    _comparison(doc, report)
    for i, site in enumerate(report["sites"], start=1):
        _site(doc, site, i)
    doc.evidence_index()
    html = (f'<!doctype html>\n<html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title}</title><style>{_CSS}</style></head>\n<body><main>\n'
            + "\n".join(doc.html) + "\n</main></body></html>\n")
    files = {
        "report.md": "\n".join(doc.md).rstrip() + "\n",
        "report.html": html,
        "report.json": json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as tmp:
        for name, contents in files.items():
            (Path(tmp) / name).write_text(contents, encoding="utf-8")
        for name in files:
            os.replace(Path(tmp) / name, output / name)
