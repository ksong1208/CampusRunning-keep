"""CI 冒烟校验：FIT 产物完整性 + Web 路由可用性。

由 .github/workflows/ci.yml 在生成冒烟之后调用，也可本地执行：

    python main.py single --date 2026-01-01 --distance 2.0 --output-dir ci-out --format fit
    python scripts/ci_smoke.py
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIT = ROOT / "ci-out" / "2026-01-01_2.0km.fit"
ROUTES = ("/", "/api/defaults", "/api/tracks", "/api/keep/status")


def check_fit() -> None:
    if not FIT.is_file():
        raise SystemExit(f"[×] 缺少 FIT 产物：{FIT}")

    data = FIT.read_bytes()
    if len(data) < 1000:
        raise SystemExit(f"[×] FIT 文件过小：{len(data)} 字节")
    if data[8:12] != b".FIT":
        raise SystemExit(f"[×] FIT 文件头异常：{data[8:12]!r}")

    print(f"[√] FIT 产物正常：{FIT.name}，{len(data)} 字节")


def check_web() -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    from web.routes import create_app

    client = create_app().test_client()
    for path in ROUTES:
        resp = client.get(path)
        if resp.status_code != 200:
            raise SystemExit(f"[×] {path} -> {resp.status_code}")
        print(f"[√] {path} -> 200")


def main() -> int:
    check_fit()
    check_web()
    print("[√] 冒烟校验全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
