"""Evidence-backed signals in documents, linked assets and captured responses."""

import json
import re
from urllib.parse import urlsplit

import tinycss2

from .collector import document_base
from .javascript import auth_name, endpoint_pattern, requests_in
from .model import Page, evidence, metric

LABELS = {
    "frameworks": "프레임워크 후보", "bundlers": "번들러 후보", "meta_tags": "메타태그",
    "script_assets": "외부 스크립트 자산 수", "style_assets": "외부 스타일 자산 수",
    "libraries": "라이브러리 후보", "image_formats": "이미지 포맷 후보",
    "breakpoints": "반응형 너비 조건", "endpoints": "API 요청 패턴",
    "auth_headers": "인증·요청 검증 헤더 흔적", "response_schemas": "관측 응답 스키마",
    "server_headers": "서버·CDN 관련 응답 헤더",
}

# Each rule has a distinct scope. For example a link to Next.js documentation
# is not evidence about the framework that produced this page.
_HTML_MARKERS = {
    "frameworks": {
        "Next.js": "script#__NEXT_DATA__", "Nuxt": "script#__NUXT_DATA__, #__nuxt[data-server-rendered]",
        "Vue": "[data-v-app], [data-server-rendered='true'][data-vue-ssr-id]",
        "Angular": "[ng-version]", "React": "[data-reactroot]",
        "SvelteKit": "[data-sveltekit-preload-data], [data-sveltekit-hydrate]",
    },
}
_JS_MARKERS = {
    "frameworks": {
        "React": r"\b(?:React\.createElement|ReactDOM\.(?:createRoot|hydrateRoot|render))\b",
        "Vue": r"\bVue\.(?:createApp|createSSRApp|component)\b",
        "Nuxt": r"\bwindow\.__NUXT__\b", "Next.js": r"\bself\.__next_f\b",
    },
    "bundlers": {"webpack": r"\b(?:__webpack_require__|webpackChunk[\w$]*)\b",
                 "Vite": r"\b(?:__vitePreload|__vite__mapDeps|import\.meta\.env)\b",
                 "Parcel": r"\bparcelRequire\w*\b"},
    "libraries": {"jQuery": r"\bjQuery\.fn\.jquery\b", "Axios": r"\baxios\.(?:create|get|post)\s*\("},
}
_PATH_MARKERS = {
    "frameworks": {
        "Next.js": r"/_next/static/", "Nuxt": r"/_nuxt/",
        "React": r"/react(?:-dom)?(?:\.production|\.development|[.-]\d)[^/]*\.js$",
        "Vue": r"/vue(?:\.global|\.runtime|\.esm)(?:\.[^/]*)?\.js$",
    },
    "bundlers": {"Vite": r"/@vite/client$", "webpack": r"/webpack(?:-runtime)?[.-][\w.-]+\.js$"},
    "libraries": {
        "jQuery": r"/jquery(?:(?:-|\.)\d[\w.-]*)?(?:\.min)?\.js$",
        "Bootstrap": r"/bootstrap(?:[.-][\w.-]+)?\.(?:js|css)$",
        "Axios": r"/axios(?:\.min)?\.js$", "D3": r"/d3(?:\.v\d+)?(?:\.min)?\.js$",
    },
}
_WIDTH = re.compile(
    r"\(\s*(?:(?:min-|max-)?width\s*:\s*\d*\.?\d+(?:px|em|rem)"
    r"|(?:\d*\.?\d+(?:px|em|rem)\s*(?:<=?|>=?)\s*)?width\s*(?:<=?|>=?)\s*\d*\.?\d+(?:px|em|rem)"
    r"|\d*\.?\d+(?:px|em|rem)\s*(?:<=?|>=?)\s*width)\s*\)", re.I,
)
_META_CONTENT = {
    "generator", "viewport", "description", "robots", "theme-color", "charset", "color-scheme",
    "og:title", "og:type", "og:locale", "og:description", "twitter:card", "content-type",
}
_SERVER_HEADERS = {"server", "via", "x-cache", "cf-cache-status", "x-served-by", "x-powered-by", "x-vercel-cache", "cdn-cache-control", "cf-ray"}
_IMAGE_FORMATS = {"png", "jpg", "jpeg", "gif", "webp", "avif", "svg", "ico", "apng", "bmp", "tif", "tiff", "jxl"}
_SCRIPT_TYPES = {"", "module", "text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript"}


def _asset_text(resource):
    response = resource.response
    return response is not None and 200 <= response.status < 300


def _scripts(page):
    scripts = []
    for i, tag in enumerate(page.soup.find_all("script"), 1):
        script_type = tag.get("type", "").strip().lower().split(";")[0]
        if not tag.has_attr("src") and script_type in _SCRIPT_TYPES and tag.string:
            scripts.append((f"{page.response.url} · script[{i}]", str(tag.string)))
    for resource in page.resources:
        if resource.kind == "script" and _asset_text(resource):
            scripts.append((resource.response.url, resource.response.text))
    return scripts


def _add(entries, value, source, detail):
    pair = (value, evidence(source, detail))
    if pair not in entries:
        entries.append(pair)


def _measured(entries, fallback, limitation):
    values, observations = [], []
    for value, item in entries:
        if value not in values:
            values.append(value)
        if item not in observations:
            observations.append(item)
    return metric(values, observations or [fallback], limitation)


def _stack_signals(page, scripts):
    url = page.response.url
    groups = {"frameworks": [], "bundlers": [], "libraries": []}
    for group, rules in _HTML_MARKERS.items():
        for name, selector in rules.items():
            if page.soup.select_one(selector):
                _add(groups[group], name, url, f"{name} 후보 · 선택자 {selector} 일치")
    for resource in page.resources:
        if resource.kind not in {"script", "style"}:
            continue
        path = urlsplit(resource.url).path
        for group, rules in _PATH_MARKERS.items():
            for name, rule in rules.items():
                match = re.search(rule, path, re.I)
                if match:
                    _add(groups[group], name, url, f"{name} 후보 · 자산 경로 {match.group()}")
    for source, script in scripts:
        for group, rules in _JS_MARKERS.items():
            for name, rule in rules.items():
                match = re.search(rule, script)
                if match:
                    _add(groups[group], name, source, f"{name} 후보 · JS 표식 {match.group()}")
    inspected = evidence(url, f"HTML DOM·자산 경로와 읽은 JS 본문 {len(scripts)}개에서 알려진 표식 검사")
    return {
        group: _measured(entries, inspected, "표식은 사용 후보를 시사합니다. 버전·실행 여부·서버 내부 구성은 확인할 수 없습니다.")
        for group, entries in groups.items()
    }


def _metadata(page):
    entries = []
    for tag in page.soup.find_all("meta"):
        if "charset" in tag.attrs:
            name, content = "charset", str(tag["charset"])
        else:
            name = tag.get("name") or tag.get("property") or tag.get("http-equiv") or tag.get("itemprop")
            content = tag.get("content")
        if not name:
            continue
        value = {"name": name}
        if name.lower() in _META_CONTENT and content is not None:
            value["content"] = content[:500]
        _add(entries, value, page.response.url, f"meta {name}" + (f" = {value['content']}" if "content" in value else ""))
    return _measured(entries, evidence(page.response.url, "HTML meta 태그의 식별 속성 검사"),
                     "초기 HTML 기준입니다. 일반 문서 메타데이터의 값만 최대 500자로 표시합니다.")


def _asset_count(page, kind):
    urls = list(dict.fromkeys(r.url for r in page.resources if r.kind == kind))
    src = page.response.url
    return metric(len(urls), [evidence(src, f"HTML 연결 {kind} 자산 {u}") for u in urls]
                  or [evidence(src, f"HTML에 연결된 {kind} 자산 0개")],
                  "페이지별 고유 외부 URL 수입니다. 인라인 코드와 실행 중 추가되는 자산은 제외합니다.")


def _images(page):
    entries = []
    for r in page.resources:
        if r.kind != "image":
            continue
        suffix = urlsplit(r.url).path.rsplit("/", 1)[-1].lower().rsplit(".", 1)
        if len(suffix) == 2 and suffix[1] in _IMAGE_FORMATS:
            fmt = suffix[1]
            _add(entries, "jpeg" if fmt == "jpg" else fmt, page.response.url, f"이미지 경로 확장자 .{fmt} · {r.url}")
        if _asset_text(r):
            mime = r.response.headers.get("content-type", "").split(";")[0].strip().lower()
            if mime.startswith("image/"):
                _add(entries, mime[6:].split("+")[0], r.response.url, f"Content-Type {mime}")
    for tag in page.soup.select("picture source[type]"):
        mime = tag["type"].lower().strip()
        if mime.startswith("image/"):
            _add(entries, mime[6:].split("+")[0], page.response.url, f"picture source type={mime}")
    return _measured(entries, evidence(page.response.url, "이미지 URL·수집된 MIME·picture source 검사"),
                     "확장자·선언 형식·확인된 Content-Type 기준 후보입니다. 이미지 바이너리를 디코딩하지 않습니다.")


def _media_conditions(css):
    rules = list(reversed(tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True)))
    while rules:
        rule = rules.pop()
        if rule.type != "at-rule":
            continue
        if rule.lower_at_keyword == "media":
            query = tinycss2.serialize(rule.prelude).strip()
            for condition in _WIDTH.findall(query):
                yield condition, query
        if rule.content and rule.lower_at_keyword in {"media", "layer", "supports", "container", "scope"}:
            rules.extend(reversed(tinycss2.parse_rule_list(rule.content, skip_whitespace=True, skip_comments=True)))


def _breakpoints(page):
    entries = []
    css_sources = [(page.response.url, str(t.string or "")) for t in page.soup.find_all("style")]
    css_sources.extend((r.response.url, r.response.text) for r in page.resources if r.kind == "style" and _asset_text(r))
    for source, css in css_sources:
        for condition, query in _media_conditions(css):
            _add(entries, condition, source, f"CSS @media {query}")
    for tag in page.soup.select("style[media], link[media], source[media]"):
        for condition in _WIDTH.findall(tag["media"]):
            _add(entries, condition, page.response.url, f"{tag.name} media={tag['media']}")
    return _measured(entries, evidence(page.response.url, f"HTML media 속성과 CSS 본문 {len(css_sources)}개 검사"),
                     "너비에 명시된 px·em·rem 조건입니다. 실제 레이아웃 변화 및 장치별 렌더링은 측정하지 않습니다.")


def analyze_frontend(page: Page):
    result = _stack_signals(page, _scripts(page))
    result.update(meta_tags=_metadata(page), script_assets=_asset_count(page, "script"),
                  style_assets=_asset_count(page, "style"), image_formats=_images(page), breakpoints=_breakpoints(page))
    return result


def _shape(value, depth=0):
    """Describe bounded observed JSON structure, never embed response values."""
    if isinstance(value, dict):
        shape = {"type": "object"}
        if depth < 6:
            shape["properties"] = {k: _shape(v, depth + 1) for k, v in list(value.items())[:50]}
        return shape
    if isinstance(value, list):
        shape = {"type": "array"}
        if depth < 6:
            items = []
            for item in value[:12]:
                item_shape = _shape(item, depth + 1)
                if item_shape not in items:
                    items.append(item_shape)
            if items:
                shape["items"] = items[0] if len(items) == 1 else {"anyOf": items}
        return shape
    name = {str: "string", bool: "boolean", int: "integer", float: "number", type(None): "null"}[type(value)]
    return {"type": name}


def analyze_backend(page: Page):
    url = page.response.url
    base = document_base(page.soup, url)
    endpoints, headers, schemas = [], [], []
    scripts = _scripts(page)
    for source, script in scripts:
        for line, transport, method, pattern, names in requests_in(script, base):
            if pattern:
                value = {"transport": transport, "method": method, "pattern": pattern}
                _add(endpoints, value, source, f"{line}행 {transport} 호출식 · {method} {pattern}")
            for name, header_line in names:
                _add(headers, name, source, f"{header_line}행 {transport} 요청 헤더 이름 {name}")
    for request, response in page.observations:
        pattern = endpoint_pattern(request["url"], base)
        if not pattern:
            continue
        method = request.get("method", "미확인").upper()
        _add(endpoints, {"transport": "기록", "method": method, "pattern": pattern}, url,
             f"페이지에 연결된 요청 스냅샷 · {method} {pattern} · HTTP {response.status}")
        for header in request.get("request_header_names", []):
            name = auth_name(header)
            if name:
                _add(headers, name, pattern, f"기록된 요청 헤더 이름 {name}")
        mime = response.headers.get("content-type", "").split(";")[0].lower().strip()
        if not (mime == "application/json" or mime.endswith("+json")):
            continue
        try:
            data = json.loads(response.body)
            schema = _shape(data)
        except (ValueError, RecursionError):
            continue
        _add(schemas, {"endpoint": pattern, "status": response.status, "schema": schema}, pattern,
             f"기록 응답 HTTP {response.status}, {mime}, 본문 {len(response.body)}바이트 · JSON 필드와 자료형 관측")
    captured = evidence(url, f"읽은 JS 본문 {len(scripts)}개와 페이지에 연결된 요청·응답 스냅샷 {len(page.observations)}개 검사")
    server = {k.lower(): v for k, v in page.response.headers.items() if k.lower() in _SERVER_HEADERS}
    return {
        "endpoints": _measured(endpoints, captured, "호출식은 정적 후보이며 ‘기록’은 캡처된 요청입니다. 변수만 사용한 URL과 동적 호출은 놓칠 수 있습니다. 쿼리 값은 가립니다."),
        "auth_headers": _measured(headers, captured, "알려진 인증·요청 검증 헤더의 이름만 집계합니다. 서버의 인증 방식이나 인증 필수 여부는 알 수 없습니다."),
        "response_schemas": _measured(schemas, captured, "기록된 JSON 표본에서 관측한 형태입니다. 깊이 6, 객체별 필드 50개, 배열별 앞 12개로 제한하며 필수 여부를 추정하지 않습니다."),
        "server_headers": metric(server, [evidence(url, f"HTTP {page.response.status} · {k}: {v}") for k, v in server.items()]
                                 or [evidence(url, f"HTTP {page.response.status} 응답에서 서버·CDN 관련 헤더 검사")],
                                 "문서 응답 헤더의 선언값입니다. 중간 프록시와 원본 서버를 구별할 수 없습니다."),
    }
