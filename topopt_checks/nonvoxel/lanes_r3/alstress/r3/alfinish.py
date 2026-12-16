"""AL の結果(x̃ 場)を、levelset の Finisher(一様オフセットの割線法・最小幅の修理・採点と同じ判定)で仕上げ、score2 で採点する。

    python alfinish.py <case> <al.npz> <out_tag> [--no-score]
出力: r3/out/<out_tag>.npz(メッシュ)、<out_tag>_score.json(score2)、<out_tag>_fin.log
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
import judge  # noqa: E402
import ls_run2  # noqa: E402

LAB = HERE.parents[2]


def psi_from_density(case, xt_full, F, eta=0.5):
    c3 = judge.case_at(case, 3)
    xt3 = ls_run2.resample(xt_full.astype(float), F, 3, c3.fine.shape)
    mat = (xt3 > eta) & c3.domain
    hf = c3.fine.spacing
    d = (ndimage.distance_transform_edt(~mat) - 0.5) * hf - (ndimage.distance_transform_edt(mat) - 0.5) * hf  # 内側が負[mm]
    band = np.abs(d) < 1.5
    dx = (xt3 - eta)[band]
    s = float(-(dx * d[band]).sum() / (d[band] ** 2).sum())  # x̃ − η ≈ −s·d
    s = max(s, 0.05)
    psi = np.clip((eta - xt3) / (2.0 * s), -2.0, 2.0)  # psi 1 単位 ≈ 2 mm(levelset の psi と同じ尺度)
    psi[c3.keep] = -1.0
    psi[~c3.domain] = 1.0
    return psi, s, c3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case"); ap.add_argument("al"); ap.add_argument("tag")
    ap.add_argument("--no-score", action="store_true")
    ap.add_argument("--near", type=float, default=None, help="局所補強を試す下限(目標に対する安全率の割合。既定 0.9)")
    ap.add_argument("--reinf-steps", type=int, default=None, help="局所補強の繰り返し回数(既定 3)")
    ap.add_argument("--eta", type=float, default=0.5, help="npz に eta が無いときの等値面")
    args = ap.parse_args()
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    logf = open(out / f"{args.tag}_fin.log", "w", encoding="utf-8")
    t0 = time.time()

    def log(s):
        line = f"[{time.time() - t0:6.1f}s] {s}"
        print(line, flush=True); logf.write(line + "\n"); logf.flush()

    z = np.load(args.al)
    F = int(z["factor"])
    eta = float(z["eta"]) if "eta" in z.files else args.eta
    if args.near is not None:
        ls_run2.NEAR_RATIO = args.near
    if args.reinf_steps is not None:
        ls_run2.REINF_STEPS = args.reinf_steps
    psi3, s, c3 = psi_from_density(args.case, z["xt_full"], F, eta)
    log(f"== {args.case} {args.al} F={F} slope s={s:.3f}/mm  psi<0 の体積 {(psi3 < 0).sum() * c3.fine.spacing ** 3:.0f} mm³")
    fin = ls_run2.Finisher(args.case, psi3, log)
    got = None
    # 割線法の評価回数(6)は「解けない(連結が切れる)オフセット」で使い切られやすい。キャッシュを残したまま再試行し、
    # 判定の下限を 2.0 の 1.00 / 1.02 / 1.04 倍へ上げて、公式・細かい格子の両方が 2.0 以上の形を探す
    for margin in (1.0, 1.02, 1.04):
        ls_run2.SF_MIN = 2.0 * margin
        fin.judged_cache.clear()
        for key in [k for k in fin.cache if isinstance(k, tuple)]:
            del fin.cache[key]  # 補強の形(キーがタプル)が残っていると、割線法の並べ替えが落ちる
        got = fin.run()
        if got is not None:
            log(f"仕上げ: 安全率の下限 {2.0 * margin:.2f} で合格")
            break
    ls_run2.SF_MIN = 2.0
    passed = got is not None
    if not passed:
        log("仕上げ: 合格する形が作れない → 参考の形")
        got = fin.fallback()
    if got is None:
        log("形なし"); return
    v, f = got
    npz = out / f"{args.tag}.npz"
    np.savez(npz, vertices=v, faces=f)
    log(f"仕上げ完了 {time.time() - t0:.0f}s → {npz} 合格(仕上げ内の判定)={passed}")
    if not args.no_score:
        py = sys.executable
        cmd = [py, str(LAB / "ref" / "score2.py"), args.case, str(npz), "--json", str(out / f"{args.tag}_score.json")]
        r = subprocess.run(cmd, cwd=str(LAB / "ref"), capture_output=True, text=True, encoding="utf-8")
        d = json.loads((out / f"{args.tag}_score.json").read_text(encoding="utf-8")) if (out / f"{args.tag}_score.json").exists() else {}
        log("score2: valid={} vol={} sf={} sf_fine={} width={} ({}) keepout={} reasons={}".format(
            d.get("valid"), d.get("volume_mm3") and round(d["volume_mm3"]), d.get("safety_factor") and round(d["safety_factor"], 3),
            d.get("safety_factor_fine") and round(d["safety_factor_fine"], 3), d.get("min_width_mm") and round(d["min_width_mm"], 2),
            d.get("width_status"), d.get("keepout_mm3"), d.get("reasons")))
        if r.returncode:
            log("score2 stderr: " + r.stderr[-400:])
    log(f"完了 {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
