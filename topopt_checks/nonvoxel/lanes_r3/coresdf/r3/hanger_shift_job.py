"""hanger90 の追加の解き: (1) 仕上げの目標安全率を 3.0 に上げたとき(15° 傾きの余裕との引き換え)、(2) 格子原点を 0.25・0.45 ずらしたとき。
どれも score2 で採点する。入力矛盾などで失敗したら次へ進む。"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
FIN = ["finish_evals=6", "width_fix=false", "width_gate=false"]
runs = [
    ("v2s3", [], ["sf_target667=3.0", "sf_target05=3.0"]),
    ("v2c25", ["--shift", "0.25"], []),
    ("v2c45", ["--shift", "0.45"], []),
]
for tag, extra, opts in runs:
    cmd = [PY, str(ROOT / "r3" / "rs.py"), tag, "hanger90", "--module", "sdf_v2", *extra, "--opt", *FIN, *opts]
    print("==", tag, flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    print("== exit", r.returncode, flush=True)
