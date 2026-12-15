"""1 条件を最初から作り直す: 第1段(neural.py)→ 途中保存を選ぶ → 第2段(refine.py)→ 仕上げ(finish.py)→ 公式採点。

    .venv/Scripts/python.exe nn/pipeline.py <case> [--from refine|finish|score] [--it N]

dilution300 は第1段を check_from 60 で回したときの it80 から始めた(pick もそれを選ぶ)。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
SCORE = (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref/score.py")
OUT = ROOT / "nn_out"

STAGE1 = {
    "dilution120": "--iters 160 --v_start 0.10 --v_end 0.015 --lam_factor 4 --check_from 70",
    "dilution300": "--iters 160 --v_start 0.12 --v_end 0.02 --lam_factor 4 --check_from 60",
    "path600": "--iters 160 --v_start 0.08 --v_end 0.012 --lam_factor 4 --check_from 60 --aux 0.3",
    "path3000": "--iters 160 --v_start 0.15 --v_end 0.02 --lam_factor 4 --check_from 20 --aux 0.3",
}
# 最小幅の太らせ(mw_grow>0)は体積が増え続けて止まらなかった(path600 で 24 反復に 8.2k→19.9k)ので切る
REFINE = {"path600": "--iters 24 --mw_grow 0.6",
          # 第1段がどの体積でも安全率 0.6〜0.85 で、歩幅 0.5 mm・24 反復では 1.5 までしか上がらなかった
          "dilution300": "--iters 40 --step 0.75 --mw_grow 0"}  # 提出物を作った設定(最良は 2 反復目で、太らせの暴走より前)
REFINE_DEFAULT = "--iters 24 --mw_grow 0"


# 第2段の続き(nn/improve.sh: 合格した最良から歩幅 0.4 mm で削り、採点で通って体積が減ったときだけ提出物を替える)
IMPROVE = {"path600": 110, "dilution120": 80}


def pick(case: str) -> int:
    """第2段の出発点: 細格子の安全率が 1.5 以上で、いちばん体積を下げた途中保存(無ければ安全率最大)。"""
    checks = json.loads((OUT / f"{case}_run.json").read_text())["checks"]
    ok = [c for c in checks if (c.get("sf") or 0) >= 1.5]
    return (ok[-1] if ok else max(checks, key=lambda c: c.get("sf") or 0))["it"]


def sh(args: list[str], log: Path) -> None:
    print(">", " ".join(args), "→", log.name, flush=True)
    with open(log, "w") as f:
        subprocess.run(args, cwd=HERE, stdout=f, stderr=subprocess.STDOUT, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--it", type=int, help="第2段の出発点を指定する(省略時は pick)")
    ap.add_argument("--from", dest="start", default="stage1", choices=["stage1", "refine", "finish", "score"])
    a = ap.parse_args()
    c = a.case
    steps = ["stage1", "refine", "finish", "score"]
    todo = steps[steps.index(a.start):]
    OUT.mkdir(exist_ok=True)
    if "stage1" in todo:
        sh([PY, "neural.py", c] + STAGE1[c].split(), OUT / f"{c}_stage1.log")
    if "refine" in todo:
        it = a.it if a.it is not None else pick(c)
        sh([PY, "refine.py", c, "--it", str(it), "--tag", "p"] + REFINE.get(c, REFINE_DEFAULT).split(), OUT / f"{c}_refine.log")
    if "finish" in todo:
        sh([PY, "finish.py", c, "--pt", f"{c}_p_best.pt", "--fracs", "-0.04", "-0.02", "0", "0.02"], OUT / f"{c}_finish.log")
    if "score" in todo:
        sh([PY, SCORE, c, str(ROOT / "submissions" / f"{c}.npz"), "--json", str(OUT / f"score_{c}.json")],
           OUT / f"{c}_score.log")
        r = json.loads((OUT / f"score_{c}.json").read_text())
        print(json.dumps({k: r.get(k) for k in ("valid", "reasons", "volume_mm3", "safety_factor", "sf_tilt15_worst",
                                                 "min_width_mm", "thin_points")}), flush=True)
    if c in IMPROVE:
        sh(["bash", str(HERE / "improve.sh"), c, str(IMPROVE[c])], OUT / f"improve_{c}.log")


if __name__ == "__main__":
    sys.exit(main())
