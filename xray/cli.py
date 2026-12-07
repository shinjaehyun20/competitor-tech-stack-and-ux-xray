"""xray run 명령의 입력, 수집 모드 및 종료 코드."""

import argparse
from contextlib import ExitStack
from importlib.resources import files
from pathlib import Path
import sys

from .collector import normalize_url
from .fetchers import CachedFetcher, FixtureFetcher, LiveFetcher
from .har import HarFetcher
from .pipeline import build_report
from .report import write_reports


def _urls(inputs: list[str]) -> list[str]:
    urls = []
    for item in inputs:
        if item.lower().startswith(("https://", "http://")):
            entries = [(item, item)]
        else:
            path = Path(item)
            entries = [(f"{path} ({i}행)", line.strip()) for i, line in
                       enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1)]
        for location, raw in entries:
            if not raw or raw.startswith("#"):
                continue
            normalized = normalize_url(raw)
            if not normalized:
                raise ValueError(f"{location}에 유효한 HTTP(S) URL을 입력하세요.")
            urls.append(normalized)
    if not urls:
        raise ValueError("URL을 하나 이상 입력하세요.")
    return list(dict.fromkeys(urls))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="xray", description="웹 기술·UX 관측 근거를 한국어 리포트로 생성합니다.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="URL 또는 URL 목록 파일 분석")
    run.add_argument("inputs", nargs="+", metavar="URL|파일", help="HTTP(S) URL 또는 한 줄에 URL 하나인 UTF-8 파일")
    run.add_argument("-o", "--output", type=Path, default=Path("out"), help="출력 디렉터리 (기본 out)")
    run.add_argument("--depth", type=int, default=2, help="링크 탐색 최대 깊이 (진입 화면 0, 기본 2)")
    run.add_argument("--max-pages", type=int, default=20, help="대상별 최대 문서 탐색 수 (기본 20)")
    source = run.add_mutually_exclusive_group()
    source.add_argument("--live", action="store_true", help="HTTP로 페이지와 연결된 스크립트·스타일 수집")
    source.add_argument("--fixtures", type=Path, metavar="DIR", help="기본 제공 스냅샷 대신 사용할 픽스처 디렉터리")
    run.add_argument("--har", type=Path, metavar="파일", help="페이지와 연결된 XHR/fetch 관측값을 담은 HAR 1.2 파일")
    run.add_argument("--cache-dir", type=Path, default=Path(".xray-cache"), help="라이브 응답 캐시 경로")
    run.add_argument("--no-network-cache", action="store_true", help="라이브 응답 캐시 읽기·쓰기 생략")
    args = parser.parse_args(argv)
    try:
        urls = _urls(args.inputs)
        with ExitStack() as stack:
            if args.live:
                fetcher = stack.enter_context(LiveFetcher())
                if not args.no_network_cache:
                    fetcher = CachedFetcher(fetcher, args.cache_dir)
            else:
                if args.fixtures:
                    directory = args.fixtures
                else:
                    try:
                        directory = Path(str(files("xray.snapshots")))
                    except ModuleNotFoundError:
                        directory = Path(__file__).resolve().parent / "snapshots"
                fetcher = FixtureFetcher(directory)
            if args.har:
                fetcher = HarFetcher(fetcher, args.har)
            report = build_report(urls, fetcher, depth=args.depth, max_pages=args.max_pages,
                                  mode="live" if args.live else "fixture")
            if args.har:
                report["settings"]["har_sha256"] = fetcher.sha256
        write_reports(report, args.output)
    except (OSError, ValueError) as exc:
        print(f"xray 실행 오류 · {exc}", file=sys.stderr)
        return 2
    failed = [s["root"] for s in report["sites"] if not s["pages"]]
    print(f"대상 {len(urls)}개 · 화면 {sum(len(s['pages']) for s in report['sites'])}개 · 리포트 {args.output.resolve()}")
    for root in failed:
        print(f"진입 화면 수집 실패 · {root} · report.json의 errors를 확인하세요.", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
