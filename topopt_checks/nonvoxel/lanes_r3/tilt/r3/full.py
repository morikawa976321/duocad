"""1 条件の「形を作る → 傾き円錐の採点 → 採点(score2)」を順に回す(1 つの job で)。--noscore2 で score2 を省く(曲線を引くだけの形)。

    <python> r3/full.py peel <case> <run_peel の引数...> --tag NAME
    <python> r3/full.py ls   <case> <run2 の引数...>      --tag NAME

出力(r3/out/): NAME.npz(形)/ NAME.json(探索の結果)/ NAME.score2.json / NAME.tilt.json
形が無い(解なし)ときは score2 と tilt を省く。
"""
import subprocess
import sys
from pathlib import Path

LANE = Path(__file__).resolve().parents[1]
LAB = LANE.parents[1]
PY = str(LANE / ".venv" / "Scripts" / "python.exe")
OUT = LANE / "r3" / "out"
TILT_SOLVER = "pardiso"  # t1p の実測(メモリ・時間・一致)で決めた


def run(cmd):
    print(">>", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], cwd=str(LANE)).returncode


def main():
    kind, case, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
    tag = rest[rest.index("--tag") + 1]
    want_score2 = "--noscore2" not in rest
    rest = [a for a in rest if a != "--noscore2"]
    npz = OUT / f"{tag}.npz"
    skip = [a for a in rest]
    if kind == "peel":
        run([PY, "r3/run_peel.py", case] + rest)
    else:
        i = skip.index("--tag")
        del skip[i:i + 2]
        run([PY, "r3/ls/run2.py", case, "--out", str(npz)] + skip)
    if not npz.exists():
        print("形が無い", flush=True)
        return
    run([PY, "r3/tiltscore.py", case, str(npz), "--factors", "3", "--solver", TILT_SOLVER, "--json", str(OUT / f"{tag}.tilt.json")])
    if want_score2:
        run([PY, str(LAB / "ref" / "score2.py"), case, str(npz), "--json", str(OUT / f"{tag}.score2.json")])


main()
