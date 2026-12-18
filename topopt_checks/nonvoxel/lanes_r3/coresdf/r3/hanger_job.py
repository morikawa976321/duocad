"""hanger90: v2 を解き(採点と同じ強度計算で仕上げる)、保持だけの幅と比べ、最後に score2 で採点する。1本の仕事にまとめる(順番待ちを1回にするため)。
採点(score2、十数分〜数十分)は最後に回す: 間に合わなくても、解の体積・安全率(仕上げの値)・幅の分析は先に出ている。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
steps = [
    [PY, str(ROOT / "r3" / "rs.py"), "v2c", "hanger90", "--module", "sdf_v2", "--no-score", "--opt",
     "finish_evals=6", "width_fix=false", "width_gate=false"],
    [PY, str(ROOT / "r3" / "keepwidth.py"), "hanger90", str(ROOT / "r3" / "out" / "p0_hanger90.npz"),
     str(ROOT / "r3" / "out" / "v2c_hanger90.npz")],
    [PY, str(ROOT / "r3" / "rs.py"), "v2c", "hanger90", "--score-only"],
]
for cmd in steps:
    print("==", " ".join(Path(c).name if i < 2 else c for i, c in enumerate(cmd)), flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    print("== exit", r.returncode, flush=True)
