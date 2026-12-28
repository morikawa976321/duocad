"""今の方式＋傾き＋球(plus)が「全材料でも不合格」と入口で断ったときだけ、条件を見直してやり直す。断られなかった題材は plus の結果をそのまま使う。
    python plus2.py <case> <tag>      plus_<case>_s0 が済んでいること
見直し方(断った理由の文から機械的に決める):
  安全率 X が必要値に届かない → 探索の格子での割り増し(製品は一律 2.4)を 0.95·X/2 まで下げる。1 を割るなら傾きを 10→5→0° に下げて最初から
  水密でない(格子の頂点で角どうしが触れる) → 格子を半要素ずらす
完成形は製品が細かい格子で確かめ、足りなければ合格していた手前の形へ戻る(製品にある仕組み)。"""
import json, re, shutil, subprocess, sys, time
from pathlib import Path
H = Path(__file__).resolve().parent; O = H / "out"; rd = lambda p: json.loads(p.read_text(encoding="utf-8"))
case, tag = sys.argv[1:3]; base = rd(O / f"plus_{case}_s0.json"); log = []
h = float(rd(H / "rand" / f"{case}.json")["kw"]["element_size_mm"]) if case.startswith("r") else 2.0
if base["state"] == "done":
    for e in ("npz",): shutil.copy2(O / f"plus_{case}_s0.{e}", O / f"{tag}.{e}")
    for e in ("score2.json", "tilt.json"):
        if (O / f"plus_{case}_s0.{e}").exists(): shutil.copy2(O / f"plus_{case}_s0.{e}", O / f"{tag}.{e}")
    (O / f"{tag}.json").write_text(json.dumps(dict(base, same_as_plus=True), ensure_ascii=False), encoding="utf-8"); raise SystemExit
d, alpha, factor, shift, t0 = base, 10.0, 2.4, 0.0, time.perf_counter()
for k in range(6):
    w = str(d.get("warning")); m = re.search(r"安全率 ([0-9.]+) が", w); why = "水密" if "水密でない" in w else "安全率" if m else "他"
    if why == "水密" and not shift: shift = h / 2
    elif m and float(m[1]) * .95 / 2 >= 1.0 and float(m[1]) * .95 / 2 < factor: factor = float(m[1]) * .95 / 2
    elif alpha > 0: alpha, factor = {10.0: 5.0, 5.0: 0.0}[alpha], 2.4
    elif factor > 1.0: factor = max(1.0, factor * .8)
    else: break
    log.append(dict(why=why, text=w[:200], alpha=alpha, factor=round(factor, 3), shift=shift)); print("やり直し", log[-1], flush=True); (O / f"{tag}.json").unlink(missing_ok=True)
    rc = subprocess.run([sys.executable, str(H / "peelplus.py"), case, tag, "--alpha", str(alpha), "--factor", str(factor), "--shift", *[str(shift)] * 3]).returncode
    if rc == 77: raise SystemExit(77)
    if not (O / f"{tag}.json").exists(): d = dict(state="fail", warning=f"例外 {rc}"); continue
    d = rd(O / f"{tag}.json")
    if d["state"] == "done": break
(O / f"{tag}.json").write_text(json.dumps(dict(d, retries=log, total_seconds=round(time.perf_counter() - t0, 1)), ensure_ascii=False), encoding="utf-8")
