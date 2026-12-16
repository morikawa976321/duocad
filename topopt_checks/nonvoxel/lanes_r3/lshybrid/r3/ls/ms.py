"""r3 lshybrid: 設定と出発形の組(CONFIGS)を 1 本ずつ解く。

    .venv/Scripts/python.exe r3/ls/ms.py <case> <cfg名> [--from-psi2 保存した 1 mm の場] [--tag 出力名]

round 2 の run3.py(= levelset の run2.py)の 2 mm 段 → 1 mm 段 → 0.667 mm の仕上げを、設定と出発形だけ替えて走らせる。
出力: r3/out/<case>__<cfg>.{json,log,npz,_psi2.npy}。json に段ごとの時間・粗い段の指標・仕上げの全評価を残す
(粗い段の順位と仕上げ後の順位の相関、K 通りの最良の期待値の計算に使う)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import judge  # noqa: E402
import lsopt  # noqa: E402
import run3  # noqa: E402

LAB = Path(__file__).resolve().parents[4]
OUT = Path(__file__).resolve().parents[1] / "out"

DEFAULT = dict(qmax=0.8, keep=2.2, calib=False, pnorm=8, init="hull", seed=0, iters1=12, iters=25, goal2=20.0, nucl=None)

# 設定の組。2 軸: 設定(qmax・pnorm・keep・calib)と出発形(hull / holes / 既存の形)
CONFIGS = {
    "H0": dict(),                                  # round 2 の既定値そのまま
    "H1": dict(qmax=0.95),
    "H2": dict(calib=True),
    "H3": dict(pnorm=4),
    "H4": dict(pnorm=12),
    "H5": dict(keep=2.0),
    "H6": dict(keep=2.5),
    "P0": dict(init="holes", seed=0),
    "P1": dict(init="holes", seed=1),
    "P2": dict(init="holes", seed=0, qmax=0.95),
    "P3": dict(init="holes", seed=2),
    "P4": dict(init="holes", seed=3),
    "B0": dict(init="baseline"),                   # 今の方式(除外つき)の完成形
    "L0": dict(init="ls1"),                        # レベルセット 1 回目の形
    "T0": dict(init="tet"),                        # 四面体の密度法の形
    "X1": dict(qmax=0.95, pnorm=4),
    "X2": dict(qmax=0.95, calib=True),
    "X3": dict(pnorm=12, keep=2.5),
    # 今の方式の完成形 → レベルセットの仕上げだけ(1 mm 段 0 反復) / 1 mm 段を短く
    "B1": dict(init="baseline", iters=0),
    "B2": dict(init="baseline", iters=8),
    # 核生成(2 mm 段 / 1 mm 段 / 両方)
    "N1": dict(nucl=dict(s1=dict(its=(1, 3, 5, 7), n=2, r=2.5))),
    "N2": dict(nucl=dict(s2=dict(its=(0, 3, 6, 9), n=3, r=2.0))),
    "N3": dict(nucl=dict(s1=dict(its=(1, 3, 5, 7), n=2, r=2.5), s2=dict(its=(0, 3, 6, 9), n=3, r=2.0))),
}

MESH_INIT = {
    "baseline": lambda case: LAB / "ref" / "baseline_keepout" / f"A_{case}.npz",
    "ls1": lambda case: LAB / "lanes" / "levelset" / "submissions" / f"{case}.npz",
    "tet": lambda case: LAB / "lanes" / "tetdensity" / "submissions" / f"{case}.npz",
}


def mesh_psi(name: str, factor: int, path: Path) -> np.ndarray:
    """既存の形のメッシュを factor 格子の場にする(材料 ∩ 置ける所 + 保持)。"""
    d = np.load(path)
    c = judge.case_at(name, factor)
    occ = judge.occupy(name, factor, np.asarray(d["vertices"], float), np.asarray(d["faces"], np.int64))
    mask = (occ & c.domain) | c.keep
    psi = lsopt.init_psi(mask, 2.0)
    psi[c.keep] = -1.0
    psi[~c.domain] = 1.0
    return psi


def holes_mask(c, seed: int, radius_mm: float = 2.5) -> np.ndarray:
    """凸包に、最も薄い軸に沿って貫く丸穴の格子を開ける(穴の間は最小幅 + 1 mm、保持の周り 3 mm は開けない)。"""
    hull = lsopt.hull_mask(c)
    X, Y, Z = c.centers()
    coords = (X, Y, Z)
    idx = np.argwhere(hull)
    ext = (idx.max(0) - idx.min(0)) * c.fine.spacing
    axis = int(np.argmin(ext))
    a, b = [i for i in range(3) if i != axis]
    pitch = 2 * radius_mm + c.min_width + 1.0
    rng = np.random.default_rng(seed)
    off = rng.uniform(0, pitch, 2)
    ua = np.mod(coords[a] - off[0] + 0.5 * pitch, pitch) - 0.5 * pitch
    ub = np.mod(coords[b] - off[1] + 0.5 * pitch, pitch) - 0.5 * pitch
    holes = np.hypot(ua, ub) < radius_mm
    near_keep = ndimage.distance_transform_edt(~c.keep) * c.fine.spacing < radius_mm + 3.0
    return hull & ~(holes & ~near_keep)


def make_nucleator(case, spec: dict):
    """核生成: 指定の反復で、内部(表面から r+1 セル以上)の感度 G が最も低い所に、最も短い軸で貫く丸穴(半径 r mm)を n 個開ける。

    閉じた空洞は射影の穴埋めで埋まるので、穴は材料の端から端まで貫くトンネルにする。"""
    r = spec["r"] / case.fine.spacing
    sep = (2 * spec["r"] + case.min_width) / case.fine.spacing
    grids = np.meshgrid(*[np.arange(n) for n in case.fine.shape], indexing="ij", sparse=True)

    def nuc(it, psi, mat, G, g_ref, log):
        if it not in spec["its"]:
            return psi
        depth = ndimage.distance_transform_edt(mat)
        score = np.where(mat & ~case.keep & np.isfinite(G) & (depth >= r + 1.0), G, np.inf)
        made = []
        for _ in range(spec["n"]):
            flat = int(np.argmin(score))
            if not np.isfinite(score.flat[flat]):
                break
            seed = np.unravel_index(flat, score.shape)
            best = None
            for ax in range(3):
                line = mat[tuple(slice(None) if a == ax else seed[a] for a in range(3))]
                lo = hi = seed[ax]
                while lo > 0 and line[lo - 1]:
                    lo -= 1
                while hi < len(line) - 1 and line[hi + 1]:
                    hi += 1
                if best is None or hi - lo < best[0]:
                    best = (hi - lo, ax, lo, hi)
            _n, ax, lo, hi = best
            perp = sum((grids[a] - seed[a]) ** 2 for a in range(3) if a != ax)
            along = (grids[ax] >= lo - 1) & (grids[ax] <= hi + 1)
            tun = (perp <= r * r) & along & case.domain & ~case.keep
            psi = np.where(tun, np.maximum(psi, 0.6), psi)
            made.append((tuple(int(x) for x in seed), round(float(G[seed]), 3), "xyz"[ax], int(hi - lo + 1)))
            d2 = sum((grids[a] - seed[a]) ** 2 for a in range(3))
            score = np.where(d2 < sep * sep, np.inf, score)
        log(f"  核生成 it={it}: g_ref={g_ref:.3g} 穴 {len(made)} 個 {made}")
        return psi

    return nuc


def init_stage(name: str, cfg: dict, log):
    """出発形。戻り値 (psi, 格子の段, q)。段は 1(2 mm から)か 2(1 mm から)。"""
    kind = cfg["init"]
    if kind in MESH_INIT:
        psi = mesh_psi(name, 2, MESH_INIT[kind](name))
        log(f"出発形 {kind}: 1 mm 格子の場へ(2 mm 段は飛ばす)")
        return psi, 2
    c1 = judge.case_at(name, 1)
    if kind == "holes":
        mask = holes_mask(c1, cfg["seed"])
        log(f"出発形 holes seed={cfg['seed']}: 凸包 {int(lsopt.hull_mask(c1).sum())} → 穴あき {int(mask.sum())} セル")
        return lsopt.init_psi(mask, 1.0), 1
    return lsopt.init_psi(lsopt.hull_mask(c1), 1.0), 1


def pipeline(name: str, cfgname: str, cfg: dict, tag: str, from_psi2: str | None = None, stage_opt: str = "all"):
    import psutil
    OUT.mkdir(parents=True, exist_ok=True)
    t_load0 = time.time()
    # 題材の読み込み(キャッシュされる)は所要時間に入れない。今の方式の「探索秒」も読み込みを含まない
    if stage_opt != "finish":
        for fct in (1, 2, 3):
            judge.case_at(name, fct)
    else:
        judge.case_at(name, 3)
        judge.case_at(name, 1, light=True)
        if name != "hanger90":  # hanger は 0.5 mm 格子の確認をしない(Finisher.small)ので、大きい格子を作らない
            judge.case_at(name, 4, light=True)
    t_load = time.time() - t_load0
    logf = open(OUT / f"{tag}.log", "a" if stage_opt == "finish" else "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    run3.QMAX = cfg["qmax"]
    core.PNORM = float(cfg["pnorm"])
    log(f"== {name} {cfgname} {cfg} stage={stage_opt}")
    rec = dict(case=name, cfg_name=cfgname, cfg=cfg, t_load=round(t_load, 1))
    t_a = time.time()
    if stage_opt == "finish":
        rec = json.loads((OUT / f"{tag}.coarse.json").read_text(encoding="utf-8"))
        psi = np.load(OUT / f"{tag}_psi2.npy")
    elif from_psi2:
        psi = np.load(from_psi2)
        rec["from_psi2"] = from_psi2
    else:
        psi, stage = init_stage(name, cfg, log)
        q = 0.3
        if stage == 1:
            c1 = judge.case_at(name, 1)
            nuc1 = make_nucleator(c1, cfg["nucl"]["s1"]) if cfg["nucl"] and cfg["nucl"].get("s1") else None
            psi, q = run3.evolve(c1, psi, cfg["iters1"], log, last=True, goal=cfg["goal2"], nucleate=nuc1)
            c2 = judge.case_at(name, 2)
            psi = run3.resample(psi, 1, 2, c2.fine.shape)
            psi[c2.keep] = -1.0
            psi[~c2.domain] = 1.0
        t_b = time.time()
        rec["t_stage1"] = round(t_b - t_a, 1)
        c2 = judge.case_at(name, 2)
        calib = (judge.case_at(name, 3), cfg["iters"] * 2 // 5) if cfg["calib"] else None
        run3.INFO.clear()
        nuc2 = make_nucleator(c2, cfg["nucl"]["s2"]) if cfg["nucl"] and cfg["nucl"].get("s2") else None
        if cfg["iters"] > 0:
            psi, _q = run3.evolve(c2, psi, cfg["iters"], log, q=q, sf_keep=cfg["keep"], goal=cfg["goal2"], calib=calib,
                                  nucleate=nuc2)
        rec["stage2"] = dict(run3.INFO)
        rec["t_stage2"] = round(time.time() - t_b, 1)
        np.save(OUT / f"{tag}_psi2.npy", psi)
    if stage_opt != "finish":
        rec["t_coarse"] = round(time.time() - t_a, 1)
    if stage_opt == "coarse":
        rec["peak_mem_gb_coarse"] = round(psutil.Process().memory_info().peak_wset / 2**30, 2)
        (OUT / f"{tag}.coarse.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=float),
                                                encoding="utf-8")
        log(f"粗い段 完了 {rec['t_coarse']:.0f}s メモリ {rec['peak_mem_gb_coarse']} GB")
        return rec
    t_f = time.time()
    c3 = judge.case_at(name, 3)
    psi3 = run3.resample(psi, 2, 3, c3.fine.shape)
    psi3[c3.keep] = -1.0
    psi3[~c3.domain] = 1.0
    fin = run3.Finisher(name, psi3, log)
    got = fin.run()
    passed = got is not None
    if not passed:
        log("不合格: 安全率 2 の形が作れない")
        got = fin.fallback()
    rec["t_finish"] = round(time.time() - t_f, 1)
    rec["t_total"] = round(rec["t_coarse"] + rec["t_finish"], 1)
    rec["passed"] = passed
    rec["result"] = fin.result
    rec["evals"] = [[run3.label(k), None if c[0] is None else round(float(c[0]), 4), round(float(c[1]), 1)]
                    for k, c in fin.cache.items()]
    rec["judged"] = [[run3.label(k), bool(j[0]), j[1], j[2]] for k, j in fin.judged_cache.items()]
    rec["peak_mem_gb"] = round(psutil.Process().memory_info().peak_wset / 2**30, 2)
    if got is not None:
        v, f = got
        np.savez(OUT / f"{tag}.npz", vertices=v, faces=f)
    (OUT / f"{tag}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    log(f"完了 {rec['t_total']:.0f}s(粗い段 {rec['t_coarse']:.0f}s、仕上げ {rec['t_finish']:.0f}s) 合格={passed} "
        f"結果={fin.result} メモリ {rec['peak_mem_gb']} GB")
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("cfg")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--from-psi2", default=None)
    ap.add_argument("--stage", choices=("all", "coarse", "finish"), default="all", help="粗い段だけ / 仕上げだけ(粗い段の psi2 と .coarse.json を読む)")
    ap.add_argument("--set", nargs="*", default=[], help="設定の上書き key=value")
    a = ap.parse_args()
    cfg = dict(DEFAULT)
    cfg.update(CONFIGS.get(a.cfg, {}))
    for kv in a.set:
        k, v = kv.split("=", 1)
        cfg[k] = type(DEFAULT[k])(v) if DEFAULT[k] is not None and not isinstance(DEFAULT[k], bool) else (v == "1")
    tag = a.tag or f"{a.case}__{a.cfg}"
    pipeline(a.case, a.cfg, cfg, tag, a.from_psi2, a.stage)


if __name__ == "__main__":
    main()
