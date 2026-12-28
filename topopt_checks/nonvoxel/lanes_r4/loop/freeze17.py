"""第17版を固める: 計算に使うファイルの指紋(sha256 の先頭 16 桁)を frozen_v17.json に書き、主なファイルの写しを ../final/frozen_v17/ に置く。
    python freeze17.py [--check]      --check は書かずに、今のファイルが固めたときと同じかだけを見る。"""
import hashlib, json, shutil, sys, time
from pathlib import Path
L = Path(__file__).resolve().parents[1]
GLOBS = ["final/*.py", "final/cases4.json", "tilt/r3/*.py", "coresdf/r3/*.py", "widthshift/r3/*.py", "tilt/duocad/**/*.py", "coresdf/duocad/**/*.py", "../mac_overlay/*.py", "../mac_overlay/thinkpad/*.py"]
MAIN = ["one9.py", "wrap9.py", "shaveH.py", "mk_H.py", "beam.py", "beamfit.py", "adjlib.py", "nub.py", "fastlib.py", "fincache2.py", "sdf_v11.py", "slab_t.py", "eval_wall.py", "plus2.py"]
h = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()[:16]
F = {str(p.relative_to(L)).replace("\\", "/"): h(p) for g in GLOBS for p in sorted(L.glob(g)) if p.is_file()}
out = Path(__file__).with_name("frozen_v17.json")
if "--check" in sys.argv:
    old = json.loads(out.read_text(encoding="utf-8"))["files"]; d = sorted(k for k in set(old) | set(F) if old.get(k) != F.get(k))
    print("同じ" if not d else f"違う {len(d)} 件: {d[:20]}"); sys.exit(1 if d else 0)
out.write_text(json.dumps(dict(frozen="第17版: 芯(sH-corec11)・剥がし(qH-pI-hull)・梁(sH-beamh1)を仕上げ cgfe5 で流し、一番軽い形を pol(cgfemos5)で続きから削る",
                              at=time.strftime("%Y-%m-%d %H:%M"), files=F), ensure_ascii=False, indent=0), encoding="utf-8")
d = L / "final" / "frozen_v17"; d.mkdir(exist_ok=True)
for m in MAIN: shutil.copy2(L / "final" / m, d / m)
print(len(F), "件の指紋を", out.name, "に。主なファイル", len(MAIN), "件を", d)
