"""レベルセットの反復の応力の判定を切断セルに替えた試し(r3/ls_cut.py hybrid)と、その出力の採点・切断セルでの最終確認。

  1. hybrid(1 mm・0.667 mm の段の安全率と上位 4 mm² の応力を切断セル Q1 h=1 γ=1e-3 読み X で判定)を dilution120 と path600 で
  2. 出力を score2(ボクセル 0.667/0.5)で採点
  3. 出力を切断セル Q2 h=2 γ=1e-4(n=8)で測る(四面体の値と比べる読み S/X/PM)
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
LAB = Path(r"<lab>")
PY = sys.executable
ENV = dict(__import__("os").environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")


def sh(cmd, log=None):
    t0 = time.time()
    with open(log, "w", encoding="utf-8") if log else open(__import__("os").devnull, "w") as fh:
        p = subprocess.run(cmd, cwd=HERE, env=ENV, stdout=fh, stderr=subprocess.STDOUT)
    print(" ".join(map(str, cmd[1:4])), "exit", p.returncode, f"{time.time() - t0:.0f}s", flush=True)
    return p.returncode


def after(case, tag):
    npz = OUT / "ls2" / f"{tag}.npz"
    if not npz.exists():
        print("出力なし", tag, flush=True)
        return
    sh([PY, str(LAB / "ref" / "score2.py"), case, str(npz), "--json", str(OUT / f"score2_{tag}.json")], OUT / f"score2_{tag}.log")
    dump = OUT / f"case_{tag}.npz"
    sh([PY, "dump_case.py", case, str(npz), str(dump)], OUT / f"dump_{tag}.log")
    if dump.exists():
        sh([PY, "score_cc.py", str(dump), "--h", "2", "--p", "2", "--n", "8", "--gamma", "1e-4", "--json",
            str(OUT / f"real_{tag}_q2h2g4.json")], OUT / f"real_{tag}.log")


def loops():
    for case in ("dilution120", "path600"):
        tag = f"hybX_{case}"
        sh([PY, "ls_cut.py", case, "hybrid", "--reading", "X", "--tag", tag], OUT / f"loop_{tag}.log")
        after(case, tag)
    for case, mode, reading in (("dilution120", "vox", "X"), ("dilution120", "hybrid", "S"), ("dilution300", "hybrid", "X")):
        tag = f"{'hyb' + reading if mode == 'hybrid' else 'vox'}_{case}"
        sh([PY, "ls_cut.py", case, mode, "--reading", reading, "--tag", tag], OUT / f"loop_{tag}.log")
        after(case, tag)


def refs():
    """丸棒・穴あき板のボクセルと 2 次四面体(bodyfit の venv)。"""
    bf = str(LAB / "lanes" / "bodyfit" / ".venv" / "Scripts" / "python.exe")
    sh([bf, "ref_bar.py", "bar"], OUT / "ref_bar.jsonl")
    sh([bf, "ref_bar.py", "hole"], OUT / "ref_hole.jsonl")


def voxel_jitter():
    """ボクセル(0.667 mm)の原点ずらしの揺れ(同じ 7 通りのずらし)。"""
    for shape in ("dil120_A", "dil120_L2", "path600_L2"):
        sh([PY, "vox_shift.py", str(OUT / f"case_{shape}.npz"), "--json", str(OUT / f"vox_shift_{shape}.json")],
           OUT / f"vox_shift_{shape}.log")


if __name__ == "__main__":
    loops()
    voxel_jitter()
    refs()
