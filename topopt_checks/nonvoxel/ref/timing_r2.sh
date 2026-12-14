#!/usr/bin/env bash
# 2回目の levelset を1条件ずつ作り直し、所要時間と体積の再現を見る。元の提出物は上書きしない。
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lanes/levelset"
export OMP_NUM_THREADS=3 PYTHONIOENCODING=utf-8
out=<lab>/ref/rebuild_r2
mkdir -p "$out"
for c in dilution120 path600 dilution300 hanger90; do
  t=$(date +%s)
  .venv/Scripts/python.exe ls/run2.py "$c" --out "<lab>/ref/rebuild_r2/${c}_rebuild.npz" > "$out/$c.txt" 2>&1
  code=$?
  echo "$c exit=$code wall=$(( $(date +%s) - t ))s $(tail -1 "$out/$c.txt")"
  .venv/Scripts/python.exe - "$c" <<'EOF'
import sys, numpy as np
c = sys.argv[1]
def vol(p):
    d = np.load(p); t = d["vertices"][d["faces"]]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)
try:
    print(f"  mesh volume submitted {vol(f'submissions2/{c}.npz'):.1f}  rebuilt {vol(f'<lab>/ref/rebuild_r2/{c}_rebuild.npz'):.1f}")
except FileNotFoundError as e:
    print("  missing:", e.filename)
EOF
done
