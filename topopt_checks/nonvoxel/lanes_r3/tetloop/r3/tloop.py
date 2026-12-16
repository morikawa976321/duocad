"""levelset 2回目(run2.py)の最適化を、解析だけ V(0.667 mm ボクセル)と T(体に沿った2次四面体)で差し替えて回す。

    .venv/Scripts/python.exe r3/tloop.py <case> --arm V|T [--finish V|T] [--from-psi2 x.npy] [--tag name]

同じもの: 初期形(凸包)、場の格子(2 mm 段 → 1 mm 段)、射影(最小幅の開き・太らせ・連結)、速度(随伴感度の分位で正規化)、
跳ねの取り消し、仕上げ(一様オフセットの割線法・最小幅の修理)。
解析の対象: 各反復で場を 1/3 格子(0.667 mm)へ上げて射影した材料 mat3。V は mat3 をそのまま 8 節点六面体で解く
(採点の公式格子と同じ)。T は mat3 を run2.write_mesh でメッシュにして finalize し、fTetWild で四面体にして解く。
感度: V は levelset の core.adjoint_sensitivity(1/3 格子のセル)、T は tetfem の四面体ごとの値。どちらも場の格子の
材料セルの中心で読み、材料の外へは最寄りの値で延ばす(run2 と同じ)。
仕上げの判定: --finish V は 0.667 mm と 0.5 mm の格子の安全率、T は T の安全率(tetfem の定義)。どちらも最小幅の修理は同じ。
run2 の補強(高応力の所だけ足す)は、T の駆動応力を作っていないので両方で切る。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE / "ls"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import core  # noqa: E402
import judge  # noqa: E402
import lsopt  # noqa: E402
import run2  # noqa: E402
import tetfem  # noqa: E402

OUT = HERE / "out"
SF_MIN = 2.0
#: T の網目(段取り1で決めた。REPORT_r3.md 1章)
T_EDGE = float(os.environ.get("T_EDGE", "2.0"))
T_EPS = float(os.environ.get("T_EPS", "0.05"))
T_FINE = float(os.environ.get("T_FINE", "0"))  # 局所細分の辺(0 なら細分しない。段取り1で ±1.5% しか動かなかったので既定は切)
#: fTetWild の最適化を軽くする(段取り1: 網目 70 → 36 秒、SF_T +1%)
T_FTW = dict(num_opt_iter=int(os.environ.get("T_OPT_ITER", "20")), stop_energy=float(os.environ.get("T_STOP_ENERGY", "30")))
T_RADIUS = 3.0
T_THREADS = int(os.environ.get("T_THREADS", "2"))
T_SEED = int(os.environ.get("T_SEED", "0"))      # 網目の揺れ: 入力の頂点を順に並べ替える種(0 は並べ替えない)


def cell_centers(grid, mask):
    idx = np.argwhere(mask)
    return np.asarray(grid.origin, float) + (idx + 0.5) * float(grid.spacing), idx


class VAnalyzer:
    name = "V"

    def __call__(self, c3, mat3, adjoint=False):
        r = core.strength(c3, mat3, want_field=False, adjoint=adjoint)
        if r.get("sf") is None:
            return r
        out = dict(sf=r["sf"], top=r["top"])
        if adjoint:
            sens = r["sens"]
            known = np.isfinite(sens)
            ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
            ext = sens[tuple(ind)]
            fine = c3.fine

            def at(points):
                ijk = np.floor((points - np.asarray(fine.origin)) / fine.spacing).astype(int)
                ijk = np.clip(ijk, 0, np.asarray(fine.shape) - 1)
                return ext[tuple(ijk.T)]
            out["sens_at"] = at
            # V の感度はセルごとの値(セルの体積 0.667³ を掛けた量)。T と同じく体積あたりにそろえる(分位で正規化するので
            # 定数倍は効かないが、記録の値を比べられるように)
            out["sens_scale"] = 1.0 / fine.spacing ** 3
        return out


class TAnalyzer:
    name = "T"

    def __init__(self, case_name):
        self.case_name = case_name
        self.tc = tetfem.TetCase(judge.case_at(case_name, 1, light=True).prob)
        self.stats = []

    def mesh_of(self, c3, mat3):
        v, f = run2.write_mesh(c3, mat3)
        return judge.finalized(self.case_name, v, f)

    def tets(self, vf, ff):
        if T_SEED:
            rng = np.random.default_rng(T_SEED)
            perm = rng.permutation(len(vf))
            inv = np.empty_like(perm)
            inv[perm] = np.arange(len(perm))
            vf, ff = vf[perm], inv[ff]
        n4, t4 = tetfem.mesh_ftetwild(vf, ff, T_EDGE, T_EPS, threads=T_THREADS, **T_FTW)
        if T_FINE <= 0:
            return n4, t4, None
        res = self.tc.analyze(n4, t4, keep_model=True)
        if res.get("sf") is None:
            return n4, t4, None
        c, vm, member = res["centroids"], res["vm"], res["member"]
        hot = c[member & (vm >= 0.6 * res["top"])]
        d, _ = cKDTree(hot).query(n4)
        val = np.clip(T_FINE + (d - T_RADIUS) * 0.5, T_FINE, T_EDGE)
        n4b, t4b = tetfem.mesh_ftetwild(vf, ff, T_EDGE, T_EPS, threads=T_THREADS, bg=(n4, t4, val), **T_FTW)
        return n4b, t4b, res

    def __call__(self, c3, mat3, adjoint=False, mesh=None):
        t0 = time.perf_counter()
        vf, ff = mesh if mesh is not None else self.mesh_of(c3, mat3)
        try:
            n4, t4, _coarse = self.tets(vf, ff)
        except Exception as e:  # noqa: BLE001
            return dict(sf=None, reason=f"tetwild:{e}"[:80])
        t_mesh = time.perf_counter() - t0
        r = self.tc.analyze(n4, t4, adjoint=adjoint, allow_amg=True)  # 2 mm 段の大きい形は因子が 3 GB を超えた
        if r.get("sf") is None:
            return r
        self.stats.append(dict(mesh_s=round(t_mesh, 1), solve_s=r["seconds"], dof=r["dof"], pardiso_mb=r["pardiso_mb"],
                               residual=r["residual"]))
        out = dict(sf=r["sf"], top=r["top"], dof=r["dof"])
        if adjoint:
            tree = cKDTree(r["tet_centroids"])
            s = r["sens_tet"]

            def at(points):
                return s[tree.query(points)[1]]
            out["sens_at"] = at
            out["sens_scale"] = 1.0
        return out


def analyze_field(case, psi, mat, analyzer, adjoint):
    """場 psi(case の格子)を 1/3 格子へ上げて射影し、解析する。感度は case の格子の材料セル(保持を除く)へ写す。"""
    c3 = judge.case_at(case.name, 3)
    psi3 = run2.resample(psi, case.factor, 3, c3.fine.shape) if case.factor != 3 else psi.copy()
    psi3[c3.keep] = -1.0
    psi3[~c3.domain] = 1.0
    mat3, ok3 = run2.project(c3, psi3)
    if not ok3:
        return dict(sf=None, reason="project3")
    res = analyzer(c3, mat3, adjoint=adjoint)
    if res.get("sf") is None or not adjoint:
        return res
    G = np.full(mat.shape, np.nan)
    cells = mat & ~case.keep
    pts, idx = cell_centers(case.fine, cells)
    G[tuple(idx.T)] = res["sens_at"](pts) * res["sens_scale"]
    res["sens"] = G
    res["vol3"] = float(mat3.sum() * c3.fine.spacing ** 3)
    return res


def evolve(case, psi, iters, log, analyzer, q=0.3, dt=0.3, smooth=0.7, slack=0.25, sf_keep=2.2, goal=run2.GOAL,
           last=False, trace=None):
    """run2.evolve の写し。解析を analyze_field に替えた(較正の分岐は使わないので外した)。"""
    project, connect = run2.project, run2.connect
    r_cells = 0.5 * case.min_width / case.fine.spacing
    best, best_any = None, None
    prev = None
    prev_top = None
    dt0 = dt
    psi, fixed = connect(case, psi, slack)
    if fixed:
        log("段の始め: 保持が切れていた → 経路を守った")
    for it in range(iters):
        t0 = time.time()
        mat, ok = project(case, psi, slack)
        if not ok and prev is not None:
            p_psi, p_mat, p_V, p_near = prev
            path = lsopt.link_paths(case, p_mat)
            guard = (ndimage.distance_transform_edt(~path) <= r_cells + 0.5) & case.domain
            psi = np.where(guard, np.minimum(psi, -0.3), psi)
            mat, ok = project(case, psi, slack)
            if not ok:
                psi = np.where(p_mat & ~mat, np.minimum(psi, -0.3), psi)
                mat, ok = project(case, psi, slack)
            if not ok:
                dt *= 0.5
                psi = np.where(p_near | p_mat, p_psi - dt * p_V, 1.0)
                psi[case.keep] = -1.0
                psi[~case.domain] = 1.0
                log(f"{it}: 保持が切れた → dt={dt:.2f} でやり直し")
                continue
        if run2.REINIT:
            psi = run2.reinit_band(psi, mat)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        res = analyze_field(case, psi, mat, analyzer, adjoint=True)
        if res.get("sf") is None:
            log(f"{it}: 解けない {res.get('reason')}")
            if prev is None:
                raise RuntimeError("出発形が解けない")
            psi = prev[0]
            dt *= 0.5
            continue
        vol = res["vol3"]
        jump = 2.0 if last else 1.5
        if prev is not None and res["top"] > max(jump * prev_top, (jump - 0.2) * goal):
            if last:
                log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} 応力が跳ねた → この段を打ち切る")
                return prev[0], q
            dt *= 0.5
            p_psi, p_mat, p_V, p_near = prev
            psi = np.clip(np.where(p_near | p_mat, p_psi - dt * p_V, 1.0), -1.0, 1.0)
            psi[case.keep] = -1.0
            psi[~case.domain] = 1.0
            log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} 応力が跳ねた → 取り消して dt={dt:.2f}")
            continue
        prev_top = res["top"]
        if trace is not None:
            trace.append(dict(stage=case.factor, it=it, vol=round(vol), sf=round(res["sf"], 4), t=round(time.time() - t0, 1)))
        if res["sf"] >= sf_keep and (best is None or vol < best[0]):
            best = (vol, psi.copy(), res["sf"])
        if best_any is None or vol * max(1.0, sf_keep / res["sf"]) < best_any[0] * max(1.0, sf_keep / best_any[2]):
            best_any = (vol, psi.copy(), res["sf"])
        neg = float(np.clip((1.15 * goal - res["top"]) / (0.3 * goal), 0.2, 1.0))
        G = res["sens"]
        known = np.isfinite(G)
        ind = ndimage.distance_transform_edt(~known, return_distances=False, return_indices=True)
        Gx = G[tuple(ind)]
        surf = known & ndimage.binary_dilation(~mat)
        g_ref = max(float(np.quantile(G[surf], q)), 1e-3 * float(np.nanmax(G)))
        V = np.where(Gx >= g_ref, np.minimum(Gx / g_ref - 1.0, 1.5), np.maximum(Gx / g_ref - 1.0, -1.0) * neg)
        near = ndimage.distance_transform_edt(~mat) <= 3.0
        prev = (psi.copy(), mat, V, near)
        psi = np.where(near | mat, psi - dt * V, 1.0)
        psi = np.clip(ndimage.gaussian_filter(psi, smooth), -1.0, 1.0)
        psi[case.keep] = -1.0
        psi[~case.domain] = 1.0
        q = float(np.clip(q + 0.12 * (goal - res["top"]) / goal, 0.02, 0.8))
        log(f"{it}: vol={vol:8.0f} sf={res['sf']:.3f} top={res['top']:.2f} q={q:.2f} dt={dt:.2f} "
            f"t={time.time() - t0:.1f}s")
        dt = min(dt0, dt * 1.2)
    if last:
        return psi, q
    pick = best or best_any
    log(f"段の最良 vol={pick[0]:.0f} sf={pick[2]:.3f}" + ("" if best else f"(安全率 {sf_keep} に届かない)"))
    return pick[1], q


class Finisher(run2.Finisher):
    """run2.Finisher の写しで、(1) 判定を analyzer に替え、(2) 最小幅の修理を探索で測る形の側に入れたもの。

    run2 は修理の前の形の安全率でオフセットを探し、合否だけ修理の後で見ていた。T では修理で足した材料の付け根に応力が集まり、
    修理の前の 2.17 が後で 1.69 になって探索が行き詰まった(段取り2の1回目、dilution120)。V と T で同じにするため両方を替えた。
    """

    def __init__(self, name, psi3, log, analyzer):
        super().__init__(name, psi3, log)
        self.an = analyzer
        self.rep = {}

    def repaired(self, off):
        """オフセット off の形に最小幅の修理をかけた (材料, 幅の判定, 提出メッシュ v, f, finalize 後 vf, ff)。"""
        if off in self.rep:
            return self.rep[off]
        from duocad.topopt import final_width, voxelize
        mat, ok = run2.project(self.c3, self.shifted(off), 0.25)
        if not ok or run2.REPAIRED[0]:
            self.rep[off] = None
            return None
        h = float(self.c3.grid.spacing)
        req = self.c3.min_width
        for _rep in range(6):
            v, f = run2.write_mesh(self.c3, mat)
            vf, ff = judge.finalized(self.name, v, f)
            width = final_width.measure(vf, ff, spacing=h, required_mm=req)
            width["status_mine"] = width["status"]
            if width["status"] == "pass" or _rep == 5:
                break
            sg = final_width._sampling_grid(vf, h, final_width.MAX_SAMPLES)
            soup = voxelize.TriangleSoup(positions=vf, triangles=ff, face_index=np.zeros(len(ff), dtype=np.int64))
            inside = voxelize.occupancy(soup, sg, allow_empty=True)[0]
            pts, w = run2.thin_points(inside, (req - sg.spacing) / sg.spacing)
            if not len(pts):
                break
            xyz = np.asarray(sg.origin) + (pts + 0.5) * sg.spacing
            ijk = np.clip(np.floor((xyz - np.asarray(self.c3.fine.origin)) / self.c3.fine.spacing).astype(int),
                          0, np.asarray(self.c3.fine.shape) - 1)
            mine = ~self.keep_near()[tuple(ijk.T)]
            pts, w, ijk = pts[mine], w[mine], ijk[mine]
            if not len(pts):
                width["status_mine"] = "pass"
                break
            rad = (req - 0.5 * w * sg.spacing) / self.c3.fine.spacing + 0.5
            radius = np.full(mat.shape, -1.0)
            np.maximum.at(radius, tuple(ijk.T), rad)
            dist, ind = ndimage.distance_transform_edt(radius < 0, return_indices=True)
            mat = mat | ((dist <= radius[tuple(ind)]) & self.c3.domain)
        self.rep[off] = (mat, width, v, f, vf, ff)
        return self.rep[off]

    def official(self, off):
        if off not in self.cache:
            r = self.repaired(off)
            if r is None:
                self.cache[off] = (None, np.inf, None)
                self.log(f"  off={off:+.3f} 射影で保持が切れる")
                return self.cache[off]
            mat, width, _v, _f, vf, ff = r
            res = self.an(self.c3, mat, mesh=(vf, ff)) if self.an.name == "T" else self.an(self.c3, mat)
            vol = mat.sum() * self.c3.fine.spacing ** 3
            self.cache[off] = (res.get("sf"), vol, mat)
            self.log(f"  off={off:+.3f} vol={vol:8.0f} sf({self.an.name})={res.get('sf')} 幅={width['min_width_mm']:.2f}"
                     f"({width['status_mine']})")
        return self.cache[off]

    def reinforce(self, off, target, steps=3):
        return None

    def judged(self, off):
        if off in self.judged_cache:
            return self.judged_cache[off]
        sf, _vol, mat = self.official(off)
        mat, width, v, f, vf, ff = self.rep[off]
        if self.an.name == "V":
            sf_f = judge.sf_at(self.name, 4, vf, ff)  # 0.5 mm の格子(score2 の細かい格子)
        else:
            sf_f = sf
        ok = sf is not None and sf_f is not None and min(sf, sf_f) >= SF_MIN and width["status_mine"] == "pass"
        self.log(f"  判定({self.an.name}) {run2.label(off)} 幅={width['min_width_mm']:.2f}({width['status_mine']}) "
                 f"sf={sf} 細={sf_f} → {'合格' if ok else '不合格'}")
        self.judged_cache[off] = (ok, sf, sf_f, v, f)
        return self.judged_cache[off]

    def fallback(self):
        cands = [k for k, c in self.cache.items() if c[0] is not None]
        if not cands:
            return None
        key = max(cands, key=lambda k: self.cache[k][0])
        _ok, _o, _f, v, f = self.judged(key)
        self.log(f"不合格の参考: {run2.label(key)} 材料 {self.cache[key][1]:.0f} mm³ 安全率 {self.cache[key][0]:.3f}")
        return v, f


def shift_grid(d):
    """格子の原点を (d,d,d) mm 負の向きへずらす(widthshift の shiftlib.shifted_grid と同じ差し替え)。題材を読む前に呼ぶ。"""
    from duocad.topopt import design_space as ds
    from duocad.topopt import voxelize as vx
    orig = ds.grid_for_frame

    def patched(box_lo, box_hi, **kw):
        g = orig(box_lo, box_hi, **kw)
        o = tuple(float(x) - d for x in g.origin)
        return vx.Grid(origin=o, spacing=float(g.spacing), shape=tuple(int(n) + 1 for n in g.shape))
    ds.grid_for_frame = patched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--arm", choices=["V", "T"], required=True, help="反復の中の解析")
    ap.add_argument("--finish", choices=["V", "T"], default=None, help="仕上げの判定(既定は arm と同じ)")
    ap.add_argument("--iters1", type=int, default=12)
    ap.add_argument("--iters", type=int, default=25)
    ap.add_argument("--keep", type=float, default=2.2)
    ap.add_argument("--from-psi2", default=None, help="1 mm 段の場から仕上げだけ行う")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--shift", type=float, default=0.0, help="格子の原点のずらし mm(揺れの測定)")
    a = ap.parse_args()
    if a.shift:
        shift_grid(a.shift)
    finish = a.finish or a.arm
    tag = a.tag or f"{a.case}_{a.arm}{finish}"
    OUT.mkdir(exist_ok=True)
    logf = open(OUT / f"{tag}.log", "w", encoding="utf-8")
    t_start = time.time()

    def log(s):
        line = f"[{time.time() - t_start:6.1f}s] {s}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    log(f"== {vars(a)} T_EDGE={T_EDGE} T_EPS={T_EPS} T_FINE={T_FINE} T_SEED={T_SEED} T_FTW={T_FTW} "
        f"AMG_CELLS={core.AMG_CELLS}")
    analyzers = {"V": VAnalyzer(), "T": TAnalyzer(a.case) if "T" in (a.arm, finish) else None}
    trace = []
    t_loop = 0.0
    if a.from_psi2:
        psi = np.load(a.from_psi2)
    else:
        an = analyzers[a.arm]
        c1 = judge.case_at(a.case, 1)
        psi = lsopt.init_psi(lsopt.hull_mask(c1), 1.0)
        psi, q = evolve(c1, psi, a.iters1, log, an, last=True, trace=trace)
        c2 = judge.case_at(a.case, 2)
        psi = run2.resample(psi, 1, 2, c2.fine.shape)
        psi[c2.keep] = -1.0
        psi[~c2.domain] = 1.0
        psi, _q = evolve(c2, psi, a.iters, log, an, q=q, sf_keep=a.keep, trace=trace)
        np.save(OUT / f"{tag}_psi2.npy", psi)
        t_loop = time.time() - t_start
    c3 = judge.case_at(a.case, 3)
    psi3 = run2.resample(psi, 2, 3, c3.fine.shape)
    psi3[c3.keep] = -1.0
    psi3[~c3.domain] = 1.0
    fin = Finisher(a.case, psi3, log, analyzers[finish])
    got = fin.run()
    passed = got is not None
    if not passed:
        log("不合格: 安全率 2 の形が作れない")
        got = fin.fallback()
    seconds = time.time() - t_start
    rec = dict(case=a.case, arm=a.arm, finish=finish, passed=passed, seconds=round(seconds, 1), loop_seconds=round(t_loop, 1),
               T_EDGE=T_EDGE, T_EPS=T_EPS, T_FINE=T_FINE, T_SEED=T_SEED, trace=trace,
               t_stats=analyzers["T"].stats if analyzers["T"] else None,
               finish_evals={str(k): (c[0], round(c[1]) if np.isfinite(c[1]) else None) for k, c in fin.cache.items()})
    if got is not None:
        v, f = got
        np.savez(OUT / f"{tag}.npz", vertices=v, faces=f)
        rec["mesh"] = str(OUT / f"{tag}.npz")
    (OUT / f"{tag}.json").write_text(json.dumps(rec, indent=1, default=float), encoding="utf-8")
    log(f"完了 {seconds:.0f}s passed={passed}")


if __name__ == "__main__":
    main()
