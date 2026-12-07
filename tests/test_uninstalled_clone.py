import subprocess
import sys
from pathlib import Path


def test_python_m_xray_works_without_editable_install(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    urls_txt = root / "tests/fixtures/urls.txt"
    out_dir = tmp_path / "report_out"
    res = subprocess.run(
        [sys.executable, "-m", "xray", "run", str(urls_txt), "-o", str(out_dir)],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert (out_dir / "report.html").is_file()
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
