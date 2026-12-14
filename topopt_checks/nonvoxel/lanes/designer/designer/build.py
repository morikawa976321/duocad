"""採用した形を submissions/<case>.npz に書き出す。  使い方: .venv/Scripts/python.exe designer/build.py [case ...]"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import geom as g  # noqa: E402
import dilution  # noqa: E402
import path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

CHOSEN = {
    "dilution120": (dilution.fan_beam, dict(b_root=15.0)),
    "path600": (path.two_bar, dict(tb=6.5, wy=7.0)),
    # 安全率 2 に届かない（約 1.65）。B の固定面の上の縁が支配する。REPORT.md 参照
    "path3000": (path.wedge, dict(xb0=50, ta=11, wa=16, r=5)),
    "dilution300": (dilution.plate_b, dict(h0=27, b=6, back=24, flare=9, flare_len=28, r=4, clear_r=8)),
}


def build(case: str) -> Path:
    fn, kw = CHOSEN[case]
    tuned = Path(__file__).resolve().parent / "tuned" / f"{case}.json"
    if tuned.exists():  # search.py で寸法を詰めた結果（形の関数は CHOSEN と同じ）
        import json
        kw = json.loads(tuned.read_text(encoding="utf-8"))
    out = ROOT / "submissions" / f"{case}.npz"
    out.parent.mkdir(exist_ok=True)
    g.save(out, fn(**kw))
    return out


if __name__ == "__main__":
    for c in sys.argv[1:] or list(CHOSEN):
        print(build(c))
