"""荷重の傾き(円錐)を測る共通部品(tilt 担当、3回目)。

線形なので、公称の向き u・直交する e1・e2 の単位荷重 3 つの解から、傾き θ・方位 φ の荷重の応力は
    σ(θ, φ) = cosθ σ0 + sinθ (cosφ σ1 + sinφ σ2)
で追加の求解なしに出る。方向の重み W = [cosθ, sinθ cosφ, sinθ sinφ] を行に持つ (K,3) の表で扱う。
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import numpy as np

os.environ.setdefault("TOPOPT_THREADS", os.environ.get("OMP_NUM_THREADS", "2"))
LANE = Path(__file__).resolve().parents[1]
LAB = LANE.parents[1]
for p in (LANE, LANE / "topopt_checks", LANE / "topopt_checks" / "sdf_remodel"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bench_common import NullEvents, load_problem, orthogonal_axes  # noqa: E402,F401
from duocad.topopt import acceptance, anchor, fem, final_check, finalize, stress, voxelize  # noqa: E402

MODELS = {"dilution": "topopt_idle_dilution_small", "path": "topopt_idle_path_small"}
KW = {
    "dilution120": dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=0.4),
    "dilution300": dict(element_size_mm=2.0, min_width_mm=4.0, load_scale=1.0),
    "path600": dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=0.2),
    "path3000": dict(element_size_mm=2.0, min_width_mm=6.0, load_scale=1.0),
}
TARGET_SF = 2.0


def peak_mem_gb() -> float:
    """このプロセスの作業セットのピーク [GB](Windows)。"""
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                          "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                          "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

    pmc = PMC()
    pmc.cb = ctypes.sizeof(pmc)
    ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.PeakWorkingSetSize / 2**30


def model_file(case: str, tier: str | None = "A") -> str:
    """tier None / "none" は除外ソリッドの無い元のモデル(ref/score2.py と同じ)。"""
    base = MODELS["dilution" if case.startswith("dilution") else "path"]
    if tier in (None, "", "none"):
        return f"{base}.json"
    return f"{base}__ko{tier}_{case}.json"


def load_case(case: str, tier: str = "A", target: float = TARGET_SF):
    return load_problem(model_file(case, tier), target_safety_factor=target, **KW[case])


def cone_weights(alpha_deg: float, ring_step: float = 5.0, n_az: int = 8):
    """円錐 α の方向の重み (K,3) と (θ, φ) の表。先頭は公称(θ=0)。θ は ring_step の倍数と α。"""
    rings = []
    if alpha_deg > 0:
        n = int(alpha_deg / ring_step + 1e-9)
        rings = [ring_step * i for i in range(1, n + 1)]
        if not rings or abs(rings[-1] - alpha_deg) > 1e-9:
            rings.append(float(alpha_deg))
    rows, meta = [[1.0, 0.0, 0.0]], [(0.0, 0.0)]
    for th in rings:
        t = math.radians(th)
        for k in range(n_az):
            ph = 2.0 * math.pi * k / n_az
            rows.append([math.cos(t), math.sin(t) * math.cos(ph), math.sin(t) * math.sin(ph)])
            meta.append((th, math.degrees(ph)))
    return np.asarray(rows), np.asarray(meta)


def tilted_loads(table, load_faces, forces):
    """e1・e2 方向(各荷重と同じ大きさ)の節点荷重 (l1, l2)。bench_common.evaluate_off_axis_sf と同じ軸。"""
    forces = np.asarray(forces, float)
    l1 = l2 = None
    for i, face in enumerate(load_faces):
        mag = float(np.linalg.norm(forces[i]))
        e1, e2 = orthogonal_axes(forces[i])
        a = table.load_vector([face], tuple(float(x) for x in mag * e1))
        b = table.load_vector([face], tuple(float(x) for x in mag * e2))
        l1 = a if l1 is None else l1 + a
        l2 = b if l2 is None else l2 + b
    return l1, l2


def exposed_face_tensors(model, us, material, cells, scale):
    """露出面の面中心の応力テンソル [MPa]。戻り (T (3,N,6), 面の通し番号 (N,))。
    stress.exposed_face_von_mises と同じ面・同じ位置(部材域 cells の材料セルの、隣が空隙か格子外の面)。"""
    target = material & np.asarray(cells, dtype=bool)
    flat = np.flatnonzero(target.ravel())
    d = fem.elasticity_matrix(model.E, model.nu)
    ue = [np.asarray(u, float).ravel()[model.edof[flat]] for u in us]
    padded = np.pad(material, 1, constant_values=False)
    idx = np.unravel_index(flat, material.shape)
    parts, ids = [], []
    for f, point in enumerate(stress._FACE_POINTS):
        axis, step = f // 2, (-1 if f % 2 == 0 else 1)
        nb = [idx[a] + 1 for a in range(3)]
        nb[axis] = nb[axis] + step
        exposed = ~padded[tuple(nb)]
        if not exposed.any():
            continue
        db = d @ stress._strain_displacement_at(*point)
        parts.append(np.stack([u[exposed] @ db.T for u in ue]) * scale.stress_factor)
        ids.append(flat[exposed] * 6 + f)
    if not parts:
        return np.zeros((3, 0, 6)), np.zeros(0, np.int64)
    return np.concatenate(parts, axis=1), np.concatenate(ids)


def top_values(T, W, count: int, chunk: int = 4):
    """各方向の「面を大きい順に並べて count 番目」の値 (K,)。T (3,N,6)、W (K,3)。面が足りなければ最小。"""
    n = T.shape[1]
    out = np.empty(len(W))
    for k0 in range(0, len(W), chunk):
        tk = np.einsum("kb,bnc->knc", W[k0:k0 + chunk], T)
        vm = stress.von_mises(tk)
        if count >= n:
            out[k0:k0 + chunk] = vm.min(axis=1)
        else:
            out[k0:k0 + chunk] = -np.partition(-vm, count - 1, axis=1)[:, count - 1]
    return out


def top_count(spacing_mm: float) -> int:
    return max(1, math.ceil(final_check.TOP_AREA_MM2 / float(spacing_mm) ** 2 - 1e-9))


def fine_setup(prob, vertices, faces, factor: int):
    """完成メッシュを探索格子の factor 分割で占有化し、部材域などを返す(final_check.inspect と同じ作り)。"""
    grid, cond = prob.prepared.space.grid, prob.prepared.conditions
    v = np.asarray(vertices, float)
    f = np.asarray(faces)
    soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
    lo, hi = final_check._crop(grid, v)
    h = float(grid.spacing)
    fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, lo)),
                         spacing=h / factor, shape=tuple(int(n) * factor for n in hi - lo))
    material = voxelize.occupancy(soup, fine, allow_empty=True)[0]
    table = anchor.build_anchors(prob.prepared.space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
    nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
    layer_c = stress.boundary_layer_cells(grid.shape, np.concatenate(nodes) if nodes else np.zeros(0, np.int64))
    layer = final_check._refine_cells(layer_c, lo, hi, factor)
    keep = (np.zeros(material.shape, bool) if cond.keep_cells is None
            else final_check._refine_cells(cond.keep_cells, lo, hi, factor))
    return dict(fine=fine, material=material, table=table, region=material & ~layer & ~keep, cond=cond)


_PARDISO = None


def pardiso_solve(model, density, rhs):
    """分解 1 回 + 後退代入(右辺の本数ぶん)。K は fem.Model.assemble、縮約は model.free。"""
    global _PARDISO
    import pypardiso
    import scipy.sparse as sp
    if _PARDISO is None:
        _PARDISO = pypardiso.PyPardisoSolver(mtype=2)
    kg = model.assemble(density, stress.PENAL)
    kfull = kg.tocsr()[model.free][:, model.free]
    kf = sp.triu(kfull, format="csr")
    kf.sort_indices()
    _PARDISO.factorize(kf)
    ff = np.ascontiguousarray(rhs[:, model.free].T)
    x = np.asarray(_PARDISO.solve(kf, ff)).reshape(len(model.free), -1).T
    out = np.zeros((rhs.shape[0], model.ndof))
    out[:, model.free] = x
    for i in range(rhs.shape[0]):  # 残差の検算(製品の fem と同じ上限)
        r = np.linalg.norm(kfull @ x[i] - rhs[i, model.free]) / max(np.linalg.norm(rhs[i, model.free]), 1e-300)
        if not r <= fem.SOLVE_RESIDUAL_TOL:
            raise RuntimeError(f"pardiso 残差 {r:.2e}")
    _PARDISO.free_memory(everything=False)
    return out


def solve3(model, material, rhs, solver="auto"):
    if solver == "pardiso":
        return pardiso_solve(model, material.astype(float), rhs), "pardiso"
    prepared = model.prepare(material.astype(float), stress.PENAL, solver=solver)
    return prepared.solve(rhs, cg_rtol=1e-8), prepared.solver


def tilt_report(prob, vertices, faces, factor: int = 3, n_az: int = 24, ring_step: float = 5.0,
                alpha_max: float = 15.0, solver: str = "auto") -> dict:
    """完成メッシュを factor 分割の格子で解き、円錐の安全率を出す。
    戻り: spacing_mm・penalty・nominal・各 θ のリングの最悪(n_az 方位)・リングを走査する前の
    採点(bench_common)と同じ 4 方位の値・円錐(0..α)の最悪。割り増し(coarse_penalty)込み。"""
    s = fine_setup(prob, vertices, faces, factor)
    fine, material, table, region, cond = s["fine"], s["material"], s["table"], s["region"], s["cond"]
    f0 = sum(table.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces))
    f1, f2 = tilted_loads(table, cond.load_faces, cond.forces)
    fixed = table.fixed_dofs(cond.fixed_faces)
    model = fem.Model(*material.shape, fixed_dofs=fixed, load=f0, extra_fixed_dofs=anchor.floating_dofs(material),
                      active_mask=material)
    U, used = solve3(model, material, np.stack([f0, f1, f2]), solver)
    scale = stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa),
                             solved_load=1.0, solved_youngs_modulus=float(model.E))
    T, _ = exposed_face_tensors(model, U, material, region, scale)
    penalty = final_check.coarse_penalty(fine.spacing)
    count = top_count(fine.spacing)
    allow = float(cond.allowable_mpa)
    rings = [ring_step * i for i in range(1, int(alpha_max / ring_step + 1e-9) + 1)]
    out = dict(spacing_mm=float(fine.spacing), penalty=float(penalty), solver=used, faces=int(T.shape[1]),
               material_cells=int(material.sum()))
    W0, _ = cone_weights(0)
    out["nominal"] = allow / (float(top_values(T, W0, count)[0]) * penalty)
    out["ring"] = {}
    out["ring4"] = {}
    for th in rings:
        t = math.radians(th)
        az = np.arange(n_az) * 2.0 * math.pi / n_az
        W = np.stack([np.full(n_az, math.cos(t)), math.sin(t) * np.cos(az), math.sin(t) * np.sin(az)], axis=1)
        sf = allow / (top_values(T, W, count) * penalty)
        out["ring"][f"{th:g}"] = float(sf.min())
        out["ring_argmin_deg"] = out.get("ring_argmin_deg", {})
        out["ring_argmin_deg"][f"{th:g}"] = float(np.degrees(az[int(np.argmin(sf))]))
        step = n_az // 4  # +e1, +e2, -e1, -e2
        out["ring4"][f"{th:g}"] = float(sf[[0, step, 2 * step, 3 * step]].min())
    # 円錐 α の最悪 = θ ≤ α のリングの最悪と公称の小さい方
    cone, run = {}, out["nominal"]
    for th in rings:
        run = min(run, out["ring"][f"{th:g}"])
        cone[f"{th:g}"] = float(run)
    out["cone"] = cone
    return out
