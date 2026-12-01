# competitor-tech-stack-and-ux-xray

하나 이상의 URL을 입력하면 초기 HTML, 연결된 자산, 기록된 요청을 분석해 한국어 벤치마킹 리포트를 만드는 로컬 CLI입니다. 비교표에서 차이를 찾고, 화면별 결과와 근거 번호를 따라 원문 URL·DOM 요소·코드 위치를 확인할 수 있습니다.

[샘플 Markdown](out/sample/report.md) · [샘플 HTML](out/sample/report.html) · [샘플 JSON](out/sample/report.json)

## 설치하고 첫 리포트 만들기

Python 3.10 이상에서 저장소 루트를 기준으로 실행합니다.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
xray run tests/fixtures/urls.txt -o out/sample/ --depth 2 --max-pages 20
```

설치 후 기본 실행은 네트워크를 사용하지 않습니다. 기본 제공 픽스처는 가상의 한국어 서비스 모루서가와 두루공방입니다. 첫 명령은 각 서비스에서 4개씩, 총 8개 화면을 분석합니다. `report.html`은 파일로 열 수 있습니다.

```bash
xray run https://moru.example/ https://duru.example/ -o out/compare/
xray run urls.txt -o out/live/ --live --depth 2 --max-pages 20
xray run urls.txt -o out/fresh/ --live --no-network-cache
xray run urls.txt -o out/with-api/ --live --har capture.har
xray run urls.txt -o out/replay/ --fixtures path/to/fixtures
```

입력 파일은 UTF-8이고 한 줄에 HTTP(S) URL 하나를 넣습니다. 빈 줄과 `#`으로 시작하는 주석을 건너뜁니다. URL과 목록 파일을 섞어도 되며 중복 주소는 첫 입력 순서로 한 번만 분석합니다.

| 옵션 | 동작 |
| --- | --- |
| `-o DIR`, `--output DIR` | 세 형식의 리포트를 쓸 디렉터리. 기본 `out/` |
| `--depth N` | 진입 화면이 깊이 0. 기본 2 |
| `--max-pages N` | 입력 URL마다 시도하는 문서 수. 기본 20. 오류·비HTML 응답도 예산에 포함 |
| `--fixtures DIR` | 지정한 픽스처의 응답만 재생. 생략 시 패키지에 포함된 픽스처 사용 |
| `--live` | httpx로 문서와 HTML에 연결된 스크립트·스타일을 GET |
| `--har FILE` | 같은 화면에서 이미 기록한 XHR/fetch 요청·응답을 로컬 HAR 1.2 파일에서 함께 읽음 |
| `--cache-dir DIR` | 라이브 응답 캐시 위치. 기본 `.xray-cache/` |
| `--no-network-cache` | 이번 라이브 실행에서 캐시 읽기·쓰기 모두 생략 |

종료 코드 0은 모든 대상에서 진입 화면을 읽었다는 뜻입니다. 하위 화면·자산 오류는 각 사이트의 `errors`에 남습니다. 일부 진입 화면을 읽을 수 없으면 나머지 대상을 계속 분석하고 세 파일을 쓴 뒤 1을 반환합니다. 잘못된 입력이나 파일 처리 오류는 2입니다. 픽스처에 없는 실사이트를 수집하려면 `--live`를 지정합니다.

## 측정 기준과 한계

| 항목 | 관측값과 해석 범위 |
| --- | --- |
| 프론트엔드 스택 | DOM 표식, 자산 경로, JS 식별자로 프레임워크·번들러·라이브러리 후보를 표시합니다. 메타태그를 나열하고 일반 문서 메타데이터의 값만 최대 500자까지 표시합니다. 표식으로 버전이나 실제 실행을 확정할 수 없습니다. |
| 자산·반응형 | 스크립트·스타일은 페이지가 참조한 고유 외부 URL 수입니다. 이미지 포맷은 경로 확장자, 선언된 MIME, 관측된 응답 헤더에서 찾습니다. CSS 미디어 쿼리와 HTML의 media 속성에서 너비 조건과 단위를 보존합니다. 실제 레이아웃 변화는 측정하지 않습니다. |
| 백엔드·API | JS 구문 트리에서 fetch와 XMLHttpRequest 호출의 메서드·URL 패턴을 찾습니다. 각 후보에는 스크립트 출처와 행이 붙습니다. 지원하는 인증 헤더의 이름을 표시하고 요청 쿼리 값은 가립니다. 실행 시 결정되는 URL, 인증 필수 여부, 서버 내부 구조는 알 수 없습니다. 서버·CDN 관련 정보는 실제 문서 응답 헤더를 그대로 인용합니다. |
| 응답 스키마 | 페이지에 연결된 픽스처 기록 또는 HAR의 JSON 본문에서 키와 자료형을 추출합니다. 비어 있거나 관측되지 않은 응답은 스키마 목록에서 제외합니다. 표본 한도는 깊이 6, 객체당 필드 50개, 배열당 첫 12개입니다. 필수 필드와 가능한 전체 타입은 결정할 수 없습니다. |
| 화면 플로우 | 동일 출처의 HTML 링크를 너비 우선 탐색합니다. `sites[].flow`의 `nodes`는 읽은 화면, `edges`는 링크 문구·출발·도착·근거, `entry_paths`는 최초 발견한 경로입니다. 경계에서 발견한 미방문 링크도 표시합니다. SPA 이벤트, 폼 제출, 실제 방문 빈도는 관측 대상에서 제외됩니다. |
| 리소스·바이트·도메인 | 리소스 수는 문서 자체를 제외한 고유 HTTP(S) 자산 URL 수입니다. srcset 후보를 모두 포함합니다. 바이트 합계는 HTML과 확인한 자산의 디코딩된 본문 길이이며 크기 미확인 개수를 함께 제공합니다. 호스트 수는 문서와 참조 자산을 합쳐 중복을 제거합니다. 브라우저가 선택한 이미지, 전송 압축, 요청 시간, Core Web Vitals는 별도 측정이 필요합니다. |
| 이미지·폼·제목 | img의 alt 속성 부재를 세며 장식 이미지의 빈 alt는 허용합니다. 입력·선택 요소의 명시적·암묵적 label 및 ARIA 이름 연결을 점검합니다. 숨김·버튼형 입력은 제외합니다. H1–H3를 DOM 순서로 읽어 H1 부재, 추가 H1, 시작·하위 단계 생략을 기록합니다. 발견 건수는 수동 검토 지점입니다. |
| 색 대비 | 동일 CSS 선언 블록에 불투명 sRGB 글자색과 배경색이 모두 있을 때 WCAG 상대 휘도로 비율을 계산합니다. 계산할 쌍이 없으면 값 목록이 비어 있습니다. 상속·조건부 규칙·선택자의 실제 적용·렌더링을 평가하지 않습니다. |
| 비교·개선점 | 진입 화면끼리 스택, API 패턴 수, 자산, 접근성 수치를 비교합니다. API 패턴 수는 메서드와 URL 패턴으로 중복 제거합니다. 화면 수는 탐색 전체 기준입니다. 개선 시사점은 관측한 건수와 해당 URL을 인용하며 공통 템플릿에 반복된 문제도 페이지별로 셉니다. |

샘플의 모루서가 첫 화면은 alt 누락, 폼 라벨 누락, 제목 단계 생략이 각각 1건입니다. 두루공방 첫 화면은 같은 세 점검에서 모두 0건입니다. 모루서가의 책 목록에는 JSON 응답 표본이 있어 필드 타입까지 표시되고, 두루공방의 프로그램 요청에는 XHR 호출식만 기록됩니다.

## 라이브 수집과 재현성

- 진입 URL의 동일 호스트 HTTP→HTTPS 이동 및 www 표준 주소 이동을 지원합니다. 이후 문서는 최종 진입 화면과 동일 출처의 링크로 한정합니다. 페이지당 새 스크립트·스타일 요청은 최대 40개이며, 개별 응답 본문은 최대 2 MiB, 리디렉션은 최대 5회입니다. 링크된 외부 CDN의 스크립트·스타일도 해당 자산 URL에서 읽습니다.
- 라이브 수집기는 JS를 실행하거나 발견한 API를 호출하지 않습니다. 브라우저에서 요청을 이미 기록했다면 개발자 도구에서 본문을 포함한 HAR를 저장해 `--har`로 연결할 수 있습니다. 리포트에는 정적 호출식과 기록된 요청이 구분됩니다. 페이지 참조 또는 Referer로 화면을 특정할 수 있는 XHR/fetch만 연결합니다. HAR 파일은 최대 64 MiB, 개별 JSON 본문은 최대 2 MiB까지 읽습니다. HAR 파일의 SHA-256을 JSON의 `settings.har_sha256`에 남깁니다.
- 캐시는 만료 시간 없이 같은 요청 URL의 응답을 재사용합니다. `responses/`에는 상태·헤더·본문 SHA-256, `bodies/`에는 HTTP 콘텐츠 디코딩을 마친 원본 본문 바이트가 저장됩니다. 최신 응답으로 별도 스냅샷을 쌓으려면 새 `--cache-dir`을 지정하세요. 캐시는 원문 헤더와 본문을 포함하므로 커밋 대상에서 제외했습니다.

## 픽스처와 출력 계약

`tests/fixtures/manifest.json`의 `responses`는 절대 URL을 상태 코드, 헤더, 상대 본문 경로에 연결합니다. `observations`는 문서 URL과 그 화면에서 실제 기록한 API 요청을 연결합니다. 각 API 응답의 본문도 같은 응답 목록에 포함합니다. `resources.json`은 통합 테스트에서 HTML 파싱 결과와 대조하는 페이지별 자산 목록입니다.

```json
{
  "responses": {
    "https://sample.example/": {"status": 200, "headers": {"content-type": "text/html"}, "body": "home.html"},
    "https://sample.example/api/list": {"status": 200, "headers": {"content-type": "application/json"}, "body": "list.json"}
  },
  "observations": {
    "https://sample.example/": [{"url": "https://sample.example/api/list", "method": "GET", "request_header_names": ["Accept"]}]
  }
}
```

JSON 스키마 버전은 `1.0`입니다. `sites[].pages[]`에서 페이지별 분석을, `sites[].flow`에서 화면 그래프를, `comparison`에서 입력 순서대로 비교 행과 개선 시사점을 읽습니다. 각 지표는 `value`, 비어 있지 않은 `evidence: [{source, observation}]`, `limitation`을 갖습니다. 미관측 항목에도 검사한 범위를 기록합니다. MD와 HTML에서는 지표 옆 번호가 같은 관측 근거를 가리킵니다.

## 테스트와 샘플 재생성

```bash
pytest -q
xray run tests/fixtures/urls.txt -o out/sample/
git diff --exit-code -- out/sample/
```

테스트는 저장된 응답이나 httpx 모의 전송을 주입합니다. 프론트 표식·API 패턴·응답 형태, 탐색 한도, 캐시 재생, 접근성 규칙, 세 출력 형식, 근거 누락 시 출력 중단을 검증합니다.
