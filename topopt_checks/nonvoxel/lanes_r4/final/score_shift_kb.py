"""完成形を、採点の格子の原点をずらして採点し直す(形は動かさない)。仕上げが採点と同じ原点の格子で一番軽い候補を選ぶので、
原点を変えると落ちる形が増えていないか(第4版と第14版で比べる)。lanes/tilt の .venv。設定は wrap.py の score2 と同じ。
    python score_shift_kb.py <出力.json> <タグ>...      タグは <方式>_<題材>_s0。mac/out か out にある形
"""
import json, sys, time
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(LAB / "lanes/widthshift/r3")); import cases4, fixmem, shiftlib  # noqa: E402
sys.path.insert(0, str(LAB / "ref")); import score, score2, keepout  # noqa: E402
fixmem.install()
for k, v in cases4.NEW.items(): score.CASES[k] = (v["model"], v["kw"])
z = keepout.zones; keepout.zones = lambda c, t: [] if c in cases4.NEW else z(c, t)
score.evaluate_off_axis_sf = lambda *x, **k: {"worst_tilted_sf": None}     # 15° は合否に入れない(wrap.py と同じ)
SHIFTS = ((0.0, 0.0, 0.0), (0.2, 0.3, 0.1), (0.35, 0.15, 0.4), (0.1, 0.45, 0.25))   # mm。採点の 2 格子(約 0.61・0.49 mm)の整数倍にならない値を、流す前に決めた
DIRS = (HERE.parent / "loop/mac/out", HERE / "out")
dst = Path(sys.argv[1]); rows = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() else {}
for tag in sys.argv[2:]:
    d = next((x for x in DIRS if (x / f"{tag}.npz").exists()), None)
    if d is None: print(tag, "形が無い"); continue
    case = tag.split("_")[1]; q = np.load(d / f"{tag}.npz")
    for s in SHIFTS:
        key = f"{tag}@{s[0]},{s[1]},{s[2]}"
        if key in rows: continue
        t0 = time.time()
        try:
            with shiftlib.shifted_grid(*s): r = score2.score2(case, q["vertices"], q["faces"])
            o = dict(valid=bool(r.get("valid")), reasons=r.get("reasons"), vol=r.get("volume_mm3"), sf=r.get("safety_factor"), sf_fine=r.get("safety_factor_fine"), w=r.get("min_width_mm"))
        except Exception as e: o = dict(error=f"{type(e).__name__}: {e}"[:200])  # noqa: BLE001
        o["seconds"] = round(time.time() - t0, 1); rows[key] = o; print(key, o, flush=True)
        dst.write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
