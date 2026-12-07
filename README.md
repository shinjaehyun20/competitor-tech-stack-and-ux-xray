# Competitor Tech-Stack & UX X-Ray (`xray`)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-2563eb)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/pytest-57%20passed-16a34a)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f172a)](LICENSE)

대상 웹사이트의 HTML·CSS·JavaScript AST(Tree-sitter) 및 선택적 HAR 1.2 네트워크 기록을 정적 분석해 **프론트엔드 프레임워크·번들러·디자인 시스템 단서, 정보구조(IA) 탐색 깊이, 접근성·시맨틱 UX 지표**를 관측 근거와 함께 한국어 비교 리포트(`report.html`, `report.md`, `report.json`)로 출력하는 분석 도구입니다.

![UX X-Ray Comparative Report](assets/report-preview.png)

## 핵심 기능

- **근거 기반 기술 스택 탐지**: 단순 정규식이 아니라 DOM 속성, CSS 토큰 패턴, `tree-sitter-javascript` AST, 리소스 헤더·경로를 교차 검증해 탐지 근거를 함께 기록합니다.
- **UX · 접근성 구조 정량화**: 랜드마크 시맨틱, 폼 레이블 연결률, 반응형 뷰포트·미디어쿼리, 이미지 차세대 포맷(`AVIF`/`WebP`) 및 대체 텍스트 비율을 사이트별로 비교합니다.
- **오프라인 픽스처 · HAR 결합 · 라이브 캐시**: 내장 스냅샷으로 설치 즉시 재현 가능하며, 실사이트 수집(`--live`) 시 로컬 SHA-256 응답 캐시와 HAR 1.2(`--har`) XHR/fetch 관측값을 결합할 수 있습니다.

## 분석 흐름

```mermaid
flowchart LR
  A["대상 URL 목록 / 오프라인 스냅샷 / HAR 1.2"] --> B["제한 깊이 크롤러 & SHA-256 캐시"]
  B --> C["Tech Stack 감지기 (DOM · CSS · JS AST)"]
  B --> D["UX · 접근성 · 리소스 지표 측정기"]
  C --> E["한국어 비교 리포트 (HTML / Markdown / JSON)"]
  D --> E
```

## 빠른 시작

```bash
pip install -e .

# 1) 내장 오프라인 스냅샷으로 즉시 비교 리포트 생성 (설치 없이 git clone 직후에도 동작)
python -m xray run tests/fixtures/urls.txt -o out/demo

# 2) 실제 웹사이트 라이브 분석
python -m xray run https://example.com -o out/live --live --depth 1 --max-pages 10
```

## 테스트

```bash
pytest
```

## 라이선스

[MIT License](LICENSE)
