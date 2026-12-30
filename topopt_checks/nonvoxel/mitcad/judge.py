"""duocad の試作と同じ採点を、作業フォルダの外を汚さずに掛ける。 python judge.py <題材> <形.npz> [...同じ題材の形]
score2(安全率 0.667・0.5 mm、空洞、設計空間の外、除外)、傾き(24 方位、1/3 と 1/4 の格子)、定義どおりの最小幅(xball、種 0)。結果は <形>.judge.json。"""
import json, subprocess, sys
from pathlib import Path
LAB = Path(__import__("os").environ["DUOCAD_LAB"]); PY = LAB / "lanes/tilt/.venv/Scripts/python.exe"; HERE = Path(__file__).resolve().parent
def run(*x, cwd=LAB / "lanes/tilt"):
    r = subprocess.run([str(PY), *map(str, x)], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", env={**__import__("os").environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    if r.returncode: print("失敗", x[0], r.returncode, r.stderr[-1500:], flush=True)
    return r
rd = lambda p: json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
case = sys.argv[1]
for n in sys.argv[2:]:
    n = Path(n).resolve(); b = n.with_suffix(""); P = lambda e: Path(str(b) + e)
    if not P(".score2.json").exists(): run(LAB / "lanes/final/wrap.py", "score2", case, n, P(".score2.json"))
    if not P(".tilt.json").exists(): run(HERE / "tilt34.py", case, n, P(".tilt.json"))
    if not P(".xb_s0.json").exists():
        run(HERE / "xall.py", case, n)
    s, t, x = rd(P(".score2.json")), rd(P(".tilt.json")), rd(P(".xb_s0.json")); why = [r for r in s.get("reasons", ["採点なし"]) if r != "width"]
    t3, t4 = t.get("factor3", {}), t.get("factor4", {}); sf0 = min(s.get("safety_factor") or 0, s.get("safety_factor_fine") or 0)
    d = dict(case=case, shape=n.name, volume=s.get("volume_mm3"), reasons=why, sf=s.get("safety_factor"), sf_fine=s.get("safety_factor_fine"), tilt15_f3=(t3.get("ring") or {}).get("15"), tilt15_f4=(t4.get("ring") or {}).get("15"), f3_penalty=t3.get("penalty"), f4_penalty=t4.get("penalty"),
             f4_nominal=t4.get("nominal"), thin=x.get("n"), thin_min=x.get("min"), thin_wide=x.get("wide"), strength_ok=not why and sf0 >= 2.0, tilt_ok=((t4.get("ring") or {}).get("15") or 0) >= 2.0, width_ok=x.get("n") == 0)
    P(".judge.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    f = lambda y: "-" if y is None else f"{y:.2f}"
    print(f"{case} {n.stem:34s} 体積 {d['volume'] or 0:7.0f}  0° {f(d['sf'])}/{f(d['sf_fine'])}  15° {f(d['tilt15_f3'])}/{f(d['tilt15_f4'])}  細い球 {d['thin']} 最小 {f(d['thin_min'])}  ほかの理由 {why}", flush=True)
