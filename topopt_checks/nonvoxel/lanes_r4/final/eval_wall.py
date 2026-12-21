"""完成形を、score2 と並べて壁厚法 P1 の 30°・45° で測る(第16版の評価用。P1 の 30° は仕上げ自身が選別に使うので、45° と面積そのものも出す)。
    python eval_wall.py <出力.json> <方式,方式,...> <題材,題材,...>      lanes/tilt の .venv
    出力は loop/mac/out と out の両方から探す。済んだ行は飛ばす。
"""
import json, sys, time
from pathlib import Path
import numpy as np
import wall4  # noqa: F401  題材の登録も行う
from wall4 import judge, cases4, W, MAXCELLS, AREA
HERE = Path(__file__).resolve().parent; DIRS = (HERE.parent / "loop/mac/out", HERE / "out")


def p1(v, f, req, tol):
    lo, hi = v.min(0) - 1, v.max(0) + 1; sp = max(req / 20, (float(np.prod(hi - lo)) / MAXCELLS) ** (1 / 3)); win = W.Window(v, f, lo, hi, sp, need_D=False); out = dict(spacing=sp)
    for deg in (30, 45):
        r = W.wall_thickness(win, v, f, 1.6 * req, phi_deg=deg); thin = (r["L"] < req - tol) & r["aligned"]; ok = r["aligned"] & np.isfinite(r["L"])
        out[f"area{deg}"] = float(r["area"][thin].sum()); out[f"minL{deg}"] = float(r["L"][ok].min()) if ok.any() else None
    out["thin"] = out["area30"] >= AREA
    return out


def main(dst, methods, cases):
    dst = Path(dst); rows = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() else {}
    for c in cases:
        for m in methods:
            tag = f"{m}_{c}_s0"
            if tag in rows: continue
            d = next((x for x in DIRS if (x / f"{tag}.score2.json").exists() and (x / f"{tag}.npz").exists()), None)
            if d is None: continue
            s = json.loads((d / f"{tag}.score2.json").read_text(encoding="utf-8")); run = d / f"{tag}.run.json"; e = (json.loads(run.read_text(encoding="utf-8")).get("extra") or {}) if run.exists() else {}
            kw = cases4.NEW[c]["kw"]; req, h = kw["min_width_mm"], kw["element_size_mm"]; t0 = time.time(); z = np.load(d / f"{tag}.npz")
            try: v, f = judge.finalized(c, z["vertices"], z["faces"]); r = p1(v, f, req, h / 4)
            except Exception as ex: r = dict(error=f"{type(ex).__name__}: {ex}"[:200])  # noqa: BLE001
            mode = json.loads(run.read_text(encoding="utf-8")).get("selection_mode") if run.exists() else None
            r.update(method=m, case=c, dir=d.name, valid=s.get("valid"), reasons=s.get("reasons"), vol=s.get("volume_mm3"), sf0=s.get("safety_factor"), sf0_fine=s.get("safety_factor_fine"),
                     product_w=s.get("min_width_mm"), mode=mode, al=e.get("al"), laps=e.get("laps"), push=e.get("push"), seconds_fin=e.get("seconds"), seconds=round(time.time() - t0, 1))
            rows[tag] = r; dst.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            print(tag, {k: (round(x, 3) if isinstance(x, float) else x) for k, x in r.items() if k in ("valid", "vol", "area30", "area45", "minL30", "mode", "al", "push", "error")}, flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2].split(","), sys.argv[3].split(","))
