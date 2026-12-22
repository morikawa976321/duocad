"""第17版の完成形を壁厚法 P1(30°・45°)で測る。中身は ../final/eval_wall.py の p1 を使い、名前の組み立てだけ第17版の印に合わせる。
    python wall17.py <出力.json> <名前の型,…> <題材,…>      名前の型の例 sH-beamh1_{c}_cgfe5。lanes/tilt の .venv で、../final から起動する
"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd())); import eval_wall as E, numpy as np
DIRS = (Path(__file__).resolve().parent / "mac/out", Path(__file__).resolve().parents[1] / "final/out")
dst = Path(sys.argv[1]); rows = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() else {}
for c in sys.argv[3].split(","):
    for pat in sys.argv[2].split(","):
        tag = pat.format(c=c)
        if tag in rows: continue
        d = next((x for x in DIRS if (x / f"{tag}.score2.json").exists() and (x / f"{tag}.npz").exists()), None)
        if d is None: continue
        kw = E.cases4.NEW[c]["kw"]; req, h = kw["min_width_mm"], kw["element_size_mm"]; z = np.load(d / f"{tag}.npz"); t0 = time.time()
        try: v, f = E.judge.finalized(c, z["vertices"], z["faces"]); r = E.p1(v, f, req, h / 4)
        except Exception as ex: r = dict(error=f"{type(ex).__name__}: {ex}"[:200])  # noqa: BLE001
        r.update(case=c, dir=d.name, seconds=round(time.time() - t0, 1)); rows[tag] = r; dst.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(tag, {k: (round(x, 3) if isinstance(x, float) else x) for k, x in r.items() if k in ("area30", "area45", "minL30", "thin", "error")}, flush=True)
