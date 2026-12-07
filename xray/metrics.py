"""HTML에서 재현 가능한 비용 및 접근성 관측값."""

from urllib.parse import urlsplit

import tinycss2
from bs4 import Comment, Tag
from tinycss2.color3 import parse_color

from .model import Page, evidence, metric


LABELS = {
    "resource_count": "HTML에 선언된 외부 리소스 수",
    "known_bytes": "크기를 확인한 본문 합계 (B)",
    "unknown_size_count": "크기 미확인 리소스 수",
    "domain_count": "요청 후보 호스트 수",
    "missing_alt": "alt 속성이 없는 이미지 수",
    "missing_label": "라벨을 확인하지 못한 폼 컨트롤 수",
    "headings": "제목 순서 (H1–H3)",
    "heading_issues": "제목 계층 점검 사항 수",
    "contrast": "명시된 CSS 색상 쌍의 대비율",
}


def analyze_performance(page: Page) -> dict:
    url = page.response.url
    resources = page.resources  # Collector deduplicates resolved HTTP(S) URLs.
    quantity = evidence(url, f"HTML에서 해석한 고유 리소스 URL {len(resources)}개")
    domains = sorted({urlsplit(u).hostname for u in [url, *(r.url for r in resources)]})
    sizes = [evidence(url, f"HTML 본문 {len(page.response.body):,} B")]
    known = len(page.response.body)
    unknown = []
    refs = []
    for resource in resources:
        refs.append(evidence(resource.url, f"HTML 리소스 참조 ({resource.kind})"))
        if resource.response is None:
            unknown.append(evidence(resource.url, "응답 본문 크기를 확인할 수 없음"))
        else:
            size = len(resource.response.body)
            known += size
            sizes.append(evidence(resource.url, f"수집된 본문 {size:,} B"))
    sizes.append(evidence(url, f"바이트 합계에서 제외한 미수집 리소스 {len(unknown)}개"))
    return {
        "resource_count": metric(len(resources), [quantity, *refs],
            "문서 자체는 제외한다. srcset 후보를 모두 세며 CSS·JS로 추가된 요청과 브라우저 캐시는 반영하지 않는다."),
        "known_bytes": metric(known, sizes,
            "HTML과 확인한 자산의 디코딩된 응답 본문만 더한다. 미확인 자산, 전송 압축 및 HTTP 헤더는 제외한다."),
        "unknown_size_count": metric(len(unknown), [quantity, *unknown],
            "크롤러가 본문을 읽지 못한 리소스 수다. 브라우저에서 실제 요청했는지는 확인하지 않는다."),
        "domain_count": metric(len(domains), [evidence(url, "문서·자산 호스트: " + ", ".join(domains))],
            "문서와 참조된 자산의 URL 호스트명을 중복 제거한다. 포트 차이와 실행 중 추가 요청은 반영하지 않는다."),
    }


def _element(tag: Tag) -> str:
    name = tag.name
    if tag.get("id"):
        return f"{name}#{tag['id']}"
    if tag.get("name"):
        return f"{name}[name={tag['name']}]"
    return name


def _label_text(tag: Tag) -> bool:
    # Text inside a nested control (notably <option>) is not its label.
    for string in tag.find_all(string=True):
        if not string.strip() or isinstance(string, Comment):
            continue
        if not string.find_parent(["select", "textarea", "script", "style", "template"]):
            return True
    return any(img.get("alt", "").strip() for img in tag.find_all("img")) or bool(
        tag.name == "img" and tag.get("alt", "").strip()
    )


def _has_label(control, labels, ids):
    if control.get("aria-label", "").strip():
        return True
    for ref in control.get("aria-labelledby", "").split():
        if ref in ids and _label_text(ids[ref]):
            return True
    control_id = control.get("id")
    if control_id in labels and ids[control_id] is control:
        return True
    wrapper = control.find_parent("label")
    if wrapper is None or wrapper.has_attr("for"):
        return False
    first_control = wrapper.select_one("button, input:not([type=hidden i]), meter, output, progress, select, textarea")
    return first_control is control and _label_text(wrapper)


def _headings(page):
    url = page.response.url
    headings = []
    seen = []
    issues = []
    previous, h1s = 0, 0
    for i, tag in enumerate(page.soup.find_all(["h1", "h2", "h3"]), 1):
        level = int(tag.name[1])
        title = tag.get_text(" ", strip=True)
        headings.append({"level": level, "text": title})
        observed = f"제목 {i} · H{level} · {title}"
        seen.append(evidence(url, observed))
        if level == 1:
            h1s += 1
            if h1s > 1:
                issues.append(evidence(url, f"{observed} · 추가 H1"))
        if level > previous + 1:
            reason = "첫 제목이 H1보다 깊음" if not previous else f"H{previous} 다음에 중간 단계 생략"
            issues.append(evidence(url, f"{observed} · {reason}"))
        previous = level
    if not h1s:
        issues.append(evidence(url, "문서에서 H1 요소를 찾지 못함"))
    summary = evidence(url, f"H1–H3 요소 {len(headings)}개 중 H1 {h1s}개")
    return {
        "headings": metric(headings, [summary, *seen], "DOM 순서의 H1–H3만 포함한다. CSS 표시 여부와 ARIA 제목은 확인하지 않는다."),
        "heading_issues": metric(len(issues), [summary, *issues],
            "H1 부재, 추가 H1, 첫 제목 또는 하위 제목의 단계 생략을 각각 센다. 문서 구조 검토를 위한 규칙이다."),
    }


def _luminance(rgb):
    def linear(channel):
        channel = min(1.0, max(0.0, channel))
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    return sum(linear(c) * weight for c, weight in zip(rgb, (0.2126, 0.7152, 0.0722)))


def _declared_pair(declarations):
    props = {}
    for item in tinycss2.parse_declaration_list(declarations, skip_comments=True, skip_whitespace=True):
        if item.type != "declaration":
            continue
        name = item.lower_name
        if name not in {"color", "background", "background-color", "background-image"}:
            continue
        value = tinycss2.serialize(item.value).strip()
        if name == "background":
            name = "background-color"  # A single opaque shorthand color is supported.
            if "background-image" not in props or not props["background-image"][1] or item.important:
                plain = parse_color(value) is not None or value.lower() == "none"
                props["background-image"] = ("none" if plain else "미확인", item.important)
        if name not in props or not props[name][1] or item.important:
            props[name] = (value, item.important)
    if "color" not in props or "background-color" not in props:
        return None
    if props.get("background-image", ("none", False))[0].lower() != "none":
        return None
    fg, bg = props["color"][0], props["background-color"][0]
    colors = [parse_color(c) for c in (fg, bg)]
    if any(getattr(c, "alpha", None) != 1 for c in colors):
        return None
    lo, hi = sorted(_luminance(c[:3]) for c in colors)
    return {"foreground": fg, "background": bg, "ratio": round((hi + 0.05) / (lo + 0.05), 2)}


def _contrast(page):
    url = page.response.url
    records = []
    observations = []
    blocks = 0

    def measure(selector, declarations, source):
        nonlocal blocks
        blocks += 1
        pair = _declared_pair(declarations)
        if pair:
            records.append({"element": selector, **pair})
            observations.append(evidence(source,
                f"{selector} · 글자 {pair['foreground']} / 배경 {pair['background']} · 대비율 {pair['ratio']}:1"))

    for i, tag in enumerate(page.soup.find_all(style=True), 1):
        measure(f"{_element(tag)} (인라인 {i})", tag["style"], url)
    sheets = [(url, tag.get_text()) for tag in page.soup.find_all("style")
              if tag.get("type", "text/css").lower() == "text/css" and not tag.get("media")]
    sheets.extend((r.url, r.response.text) for r in page.resources if r.kind == "style" and r.response)
    for source, sheet in sheets:
        for rule in tinycss2.parse_stylesheet(sheet, skip_comments=True, skip_whitespace=True):
            if rule.type == "qualified-rule":
                selector = tinycss2.serialize(rule.prelude).strip()
                measure(selector, rule.content, source)
    checked = evidence(url, f"인라인·스타일시트의 선언 블록 {blocks}개에서 계산 가능한 색상 쌍 {len(records)}개")
    return metric(records, [checked, *observations],
        "같은 선언 블록의 불투명 sRGB 글자색·배경색으로 WCAG 상대 휘도 대비율을 계산한다. "
        "중첩 규칙, 상속, 선택자 적용 여부, 배경 이미지 합성 및 최종 렌더링은 평가하지 않는다.")


def analyze_accessibility(page: Page) -> dict:
    soup = page.soup
    url = page.response.url
    images = soup.find_all("img")
    no_alt = [evidence(url, f"img {i} · alt 속성 없음 · src={img.get('src', '미지정')}")
              for i, img in enumerate(images, 1) if not img.has_attr("alt")]
    ids = {}
    for tag in soup.find_all(id=True):
        ids.setdefault(tag["id"], tag)
    labels = {tag["for"] for tag in soup.find_all("label", attrs={"for": True}) if tag["for"] and _label_text(tag)}
    controls = [tag for tag in soup.find_all(["input", "select", "textarea"])
                if tag.get("type", "").lower() not in {"hidden", "submit", "reset", "button", "image"}
                and not tag.has_attr("hidden") and tag.find_parent(attrs={"hidden": True}) is None]
    no_label = [evidence(url, f"컨트롤 {i} · {_element(tag)} · 연결된 라벨 텍스트 없음")
                for i, tag in enumerate(controls, 1) if not _has_label(tag, labels, ids)]
    return {
        "missing_alt": metric(len(no_alt), [evidence(url, f"img 요소 {len(images)}개 검사"), *no_alt],
            "alt 속성의 부재를 센다. 장식 이미지의 빈 alt는 허용하며 대체 텍스트의 의미는 평가하지 않는다."),
        "missing_label": metric(len(no_label), [evidence(url, f"입력·선택 컨트롤 {len(controls)}개 검사"), *no_label],
            "명시적·감싸는 label, aria-label, 텍스트가 있는 aria-labelledby 참조를 확인한다. "
            "숨김·버튼형 입력은 제외한다. title, placeholder와 브라우저 접근성 트리는 평가하지 않는다."),
        **_headings(page),
        "contrast": _contrast(page),
    }
