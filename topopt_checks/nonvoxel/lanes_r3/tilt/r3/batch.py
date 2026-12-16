"""full.py の行を順に回す(1 つの job にまとめて、順番待ちの回数を減らす)。

    <python> r3/batch.py <行の並びのファイル> [--reverse]

1 行 = full.py の引数(例: peel dilution120 --alpha 15 --tag p_d120_a15)。# で始まる行と空行は読み飛ばす。
`py <script> <args>` の行は、その script を同じ python で回す(tilt 以外の測定用。--tag があればそれが名前、無ければ行の文字列)。
行ごとに r3/out/<名前>.claim を作ってから始める。claim か tilt.json(py 行は .done)がある行は飛ばす。
2 本目の job が同じファイルを後ろ(--reverse)から食べても重ならない。止まった仕事の claim は手で消す。
"""
import hashlib
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

LANE = Path(__file__).resolve().parents[1]
OUT = LANE / "r3" / "out"
PY = str(LANE / ".venv" / "Scripts" / "python.exe")

lines = [raw.strip() for raw in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()]
lines = [ln for ln in lines if ln and not ln.startswith("#")]
if "--reverse" in sys.argv:
    lines.reverse()
OUT.mkdir(parents=True, exist_ok=True)
for line in lines:
    args = shlex.split(line)
    cpu = args[0] == "pycpu"  # 所要時間を比べる計測は GPU を使わない(shared/r3_gpu.md)
    is_py = args[0] == "py" or cpu
    name = args[args.index("--tag") + 1] if "--tag" in args else hashlib.md5(line.encode()).hexdigest()[:10]
    done = OUT / (f"{name}.done" if is_py else f"{name}.tilt.json")
    if done.exists():
        print("skip(done)", name, flush=True)
        continue
    try:
        os.close(os.open(OUT / f"{name}.claim", os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        print("skip(claimed)", name, flush=True)
        continue
    t0 = time.time()
    print("== start", name, time.strftime("%H:%M:%S"), flush=True)
    if is_py:
        rest = args[1:]
        if "--tag" in rest:
            i = rest.index("--tag")
            del rest[i:i + 2]
        env = dict(os.environ, LAB_FEM_DEVICE="cpu") if cpu else None
        subprocess.run([PY] + rest, cwd=str(LANE), env=env)
        (OUT / f"{name}.done").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
    else:
        subprocess.run([PY, "r3/full.py"] + args, cwd=str(LANE))
    print("== done", name, round(time.time() - t0), "s", flush=True)
