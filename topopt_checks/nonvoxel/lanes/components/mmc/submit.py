"""配置(json)から提出メッシュを作り、自分の評価と公式採点を並べる。

使い方: python mmc/submit.py <case> <layout.json> [--scale s] [--no-score]
--scale は全部の棒の半径に掛ける倍率(安全率の余りを詰める仕上げ用)。
"""
import argparse, json, subprocess, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa
from cases import make_domain
from geom import Layout

ROOT = Path(__file__).resolve().parents[1]
SCORE = (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref/score.py")


def build(dom, lay, scale=1.0, r_min=None):
    if scale != 1.0:
        lay = Layout(lay.nodes, [(i, j, max(r * scale, r_min or 0)) for i, j, r in lay.bars], lay.movable, lay.blend, lay.note, lay.kfac, lay.blend_keep, lay.opening, lay.pads)
    phi, mat = dom.material(lay)
    return lay, phi, mat


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case"); ap.add_argument("layout")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--no-score", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    note = Layout.load(a.layout).note
    dom = make_domain(a.case, wrap="wrap" in note, cover="cover" in note)
    lay, phi, mat = build(dom, Layout.load(a.layout), a.scale, dom.case.min_width / 2 + 0.3)
    res = common.strength(dom.case, mat)
    print("own sf", round(res["sf"], 4), "vol_cells", round(common.volume_mm3(mat, dom.case)))
    v, f = dom.mesh(phi, mat)
    out = Path(a.out or ROOT / "submissions" / f"{a.case}.npz")
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out, vertices=v, faces=f)
    lay.save(out.with_suffix(".layout.json"))
    dom.case.prob.cleanup()
    if not a.no_score:
        js = ROOT / "mmc" / "scores" / f"{out.stem}.json"
        subprocess.run([sys.executable, SCORE, a.case, str(out), "--json", str(js)], capture_output=True)
        d = json.loads(js.read_text(encoding="utf-8"))
        print({k: d.get(k) for k in ["valid", "reasons", "volume_mm3", "safety_factor", "peak_mpa", "sf_tilt15_worst", "min_width_mm", "thin_points"]})


if __name__ == "__main__":
    main()
