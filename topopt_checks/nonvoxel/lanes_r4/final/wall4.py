"""合格した形の最小幅を、壁厚法 P1(widthshift r3: 表面から内側へ撃つ射線の壁厚。出口の法線が 30° 以内で向かい合うものだけ、
細い面積が 4 mm² 以上で「細い」)で測り直す。製品の final_width.measure が丸い細い棒を見落とす分の偏りを見るため。lanes/tilt の .venv。

    python wall4.py [出力.json]      out/<方式>_<題材>_s0.score2.json が valid の形を全部測る

形は採点と同じく finalize(保持を足し、除外を引く)してから測る。許容は製品と同じ「標本間隔 = 要素/4」。
窓の格子は要求幅/20(widthshift と同じ)だが、セル数が 4,000 万を超える形は粗くする(使った間隔を残す)。
"""
import json, math, sys, time
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; OUT = HERE / "out"
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(LAB / "lanes/tilt/r3/ls")); sys.path.insert(0, str(LAB / "lanes/widthshift/r3"))
import cases4, core, judge  # noqa: E402
import widthlib as W  # noqa: E402
for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
AREA, MAXCELLS = 4.0, 40e6


def p1(v, f, req, tol):
    lo, hi = v.min(0) - 1, v.max(0) + 1
    sp = max(req / 20, (float(np.prod(hi - lo)) / MAXCELLS) ** (1 / 3))
    win = W.Window(v, f, lo, hi, sp, need_D=False)
    r = W.wall_thickness(win, v, f, 1.6 * req)
    thin = (r["L"] < req - tol) & r["aligned"]
    ok = r["aligned"] & np.isfinite(r["L"])
    return dict(thin=bool(r["area"][thin].sum() >= AREA), area=float(r["area"][thin].sum()),
                min_L=float(r["L"][ok].min()) if ok.any() else None, spacing=sp)


def main(dst):
    rows = json.loads(Path(dst).read_text(encoding="utf-8")) if Path(dst).exists() else {}
    for s2 in sorted(OUT.glob("*_s0.score2.json")):
        tag = s2.name[: -len(".score2.json")]
        if tag in rows: continue
        meth, case = tag.split("_")[0], tag.split("_")[1]
        if case not in cases4.NEW: continue
        s = json.loads(s2.read_text(encoding="utf-8"))
        if not s.get("valid"): continue
        kw = cases4.NEW[case]["kw"]; req, h = kw["min_width_mm"], kw["element_size_mm"]
        t0 = time.time(); z = np.load(OUT / f"{tag}.npz")
        try:
            v, f = judge.finalized(case, z["vertices"], z["faces"]); d = p1(v, f, req, h / 4)
        except Exception as e:  # noqa: BLE001  測れなかった形はそのまま記録する
            d = dict(error=f"{type(e).__name__}: {e}"[:200])
        d.update(method=meth, case=case, req=req, product_w=s.get("min_width_mm"), seconds=round(time.time() - t0, 1)); rows[tag] = d
        print(tag, d, flush=True)
        Path(dst).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(HERE / "wall4.json"))
