"""共通の仕上げ。どの方式の完成形にも、細い所を太らせ→一様に太らせ/削って、安全率 2.0 を2つの格子で満たす一番軽い形を探す(relight/r3/repair.py)。
担当の版は分割数 3 と 4(要素 2 mm で 0.667 / 0.5 mm)に固定されているので、要素の大きさが違う題材でも採点と同じ格子になるよう読み替える。relight の .venv。
    <relight の python> wrap.py fix <case> <出力.npz> <直す形.npz>
"""
import json, math, shutil, sys, time, traceback
from pathlib import Path
import grow, cases4
repair = grow.repair
def main(case, npz, start):
    npz, start = Path(npz), Path(start); tag = npz.stem; wd = grow.WORK / tag; wd.mkdir(parents=True, exist_ok=True); t0 = time.perf_counter(); info = dict(case=case, tag=tag, method="fix", start=start.name)
    try:
        grow.ensure_model(case); grow.register(); h = float(cases4.NEW[case]["kw"]["element_size_mm"]) if case in cases4.NEW else 2.0; F = {3: math.ceil(h / .67 - 1e-9), 4: math.ceil(h / .5 - 1e-9)}; orig = repair.core.load_case
        repair.core.load_case = lambda c, factor, **k: orig(c, F.get(factor, factor), **k); info["factors"] = F
        for p in (wd / "repaired.npz", wd / "repaired.json"): p.unlink(missing_ok=True)
        sys.argv = ["repair.py", case, str(start), str(wd / "repaired.npz"), "--mode", "thicken", "--shrink"]; repair.main()
        rep = json.loads((wd / "repaired.json").read_text(encoding="utf-8")) if (wd / "repaired.json").exists() else {}; info.update(repair=rep, search_seconds=round(time.perf_counter() - t0, 1))
        if not (wd / "repaired.npz").exists(): raise RuntimeError(f"直しても条件を満たす形が無い({rep.get('result')}、幅不足点 {rep.get('thin_after_repair')})")
        shutil.copy2(wd / "repaired.npz", npz); grow.write(tag, dict(info, state="done"))
    except Exception as e:
        traceback.print_exc(); grow.write(tag, dict(info, state="fail", warning=f"{type(e).__name__}: {e}"[:600], search_seconds=round(time.perf_counter() - t0, 1)))
