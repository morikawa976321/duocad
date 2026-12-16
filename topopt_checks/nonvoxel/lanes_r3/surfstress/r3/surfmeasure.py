"""探索の安全率の測り方・削る順番を差し替える(自分の clone の中だけ。製品のコードは書き換えない)。

測り方の名前: `<要素><位置>-<集約>`
  要素   h8 = 今の完全積分 trilinear hex / i9 = 非適合モード H8I9(topopt_checks/sdf_remodel/h8i9_fem.py)
  位置   c  = 要素の中心 / f = 材料の露出面の面中心(部材域のセルの面だけ)
  集約   q<N> = 部材域(位置 c は要素、位置 f はセルごとの露出面の最大)の上位から N セル分を捨てた次の値(今は q1。V = N 要素)
         t<A> = 露出面を値の大きい順に並べ、面積の合計が A mm² に達する位置の値(完成形検査と同じ規則。位置 f だけ)
  今の方式 = h8c-q1。

削る順番(rank): energy = 今の要素エネルギー / surf = セルの6面の面中心 von Mises の最大(材料の内側の面も含む)
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import numpy as np

LANE = Path(__file__).resolve().parents[1]
for _p in (LANE, LANE / "topopt_checks" / "sdf_remodel"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from duocad.topopt import acceptance, anchor, fem, stress  # noqa: E402

_NAME = re.compile(r"^(h8|i9)(c|f)-(q(\d+)|t([\d.]+))$")
_I9 = None


def parse(name: str) -> dict:
    m = _NAME.match(name)
    if not m:
        raise ValueError(f"測り方の名前が読めない: {name!r}")
    elem, loc, agg, q, t = m.groups()
    if loc == "c" and agg.startswith("t"):
        raise ValueError("要素の中心には面積の規則を使えない")
    return dict(elem=elem, loc=loc, q=None if q is None else int(q), t=None if t is None else float(t))


def i9_operators():
    global _I9
    if _I9 is None:
        from h8i9_fem import h8i9_operators
        _I9 = h8i9_operators()
    return _I9


def face_von_mises(model, u, material, scale, cells, elem: str, *, all_faces: bool = False) -> np.ndarray:
    """露出面(`all_faces` なら6面すべて)の面中心 von Mises [MPa]。形 (nx,ny,nz,6)、対象外は nan。"""
    if elem == "h8":
        return stress.exposed_face_von_mises(model, u, material, scale, cells=cells, all_faces=all_faces)
    _, db_faces, _ = i9_operators()
    material = np.asarray(material, dtype=bool)
    target = material if cells is None else material & np.asarray(cells, dtype=bool)
    out = np.full(material.shape + (6,), np.nan)
    flat = np.flatnonzero(target.ravel())
    if flat.size == 0:
        return out
    ue = np.asarray(u, dtype=float).ravel()[model.edof[flat]]
    tensors = (ue @ db_faces.reshape(36, 24).T).reshape(-1, 6, 6)
    vm = stress.von_mises(tensors) * scale.stress_factor
    padded = np.pad(material, 1, constant_values=False)
    idx = np.unravel_index(flat, material.shape)
    for f in range(6):
        axis, step = f // 2, (-1 if f % 2 == 0 else 1)
        neighbour = [idx[a] + 1 for a in range(3)]
        neighbour[axis] = neighbour[axis] + step
        exposed = np.ones(flat.size, dtype=bool) if all_faces else ~padded[tuple(neighbour)]
        column = out[..., f].reshape(-1)
        column[flat[exposed]] = vm[exposed, f]
        out[..., f] = column.reshape(material.shape)
    return out


def top_area_value(values: np.ndarray, area_mm2: float, spacing_mm: float) -> float:
    ordered = np.sort(np.asarray(values, dtype=float))[::-1]
    count = max(1, math.ceil(area_mm2 / float(spacing_mm) ** 2 - 1e-9))
    return float(ordered[min(ordered.size, count) - 1])


def representative(spec: dict, model, u, material, scale, region, spacing_mm: float) -> float:
    """部材域 `region` での代表応力 [MPa]。"""
    region = np.asarray(region, dtype=bool)
    if spec["loc"] == "c":
        field = stress.element_stress(model, np.asarray(u, dtype=float)).scaled(scale).von_mises
        picked = np.sort(field[region])[::-1]
        if picked.size == 0:
            picked = np.sort(field[material])[::-1]
        return float(picked[min(spec["q"], picked.size - 1)])
    faces = face_von_mises(model, u, material, scale, region, spec["elem"])
    finite = np.isfinite(faces)
    if not finite.any():
        raise ValueError("部材域に露出面が無い")
    if spec["t"] is not None:
        return top_area_value(faces[finite], spec["t"], spacing_mm)
    cell = np.nanmax(np.where(finite, faces, -np.inf), axis=-1)
    cell = cell[np.isfinite(cell)]
    ordered = np.sort(cell)[::-1]
    return float(ordered[min(spec["q"], ordered.size - 1)])


_ORIGINAL = {}


def install(measure: str = "ctr", rank: str = "energy") -> None:
    """測り方 `measure`(`ctr` は h8c-q1 の別名)と削る順番 `rank` を、このプロセスの探索に差し替える。"""
    name = "h8c-q1" if measure == "ctr" else measure
    spec = parse(name)
    if rank not in ("energy", "surf"):
        raise ValueError(rank)
    if name == "h8c-q1" and rank == "energy":
        return
    _ORIGINAL.setdefault("safety_check", acceptance.safety_check)
    if spec["elem"] == "i9":
        ke_cache = {}

        def element_stiffness(E: float = 1.0, nu: float = fem.POISSON_RATIO):
            key = (float(E), float(nu))
            if key not in ke_cache:
                from h8i9_fem import h8i9_operators
                ke_cache[key] = h8i9_operators(*key)[0]
            return ke_cache[key]

        fem.element_stiffness = element_stiffness

    def safety_check(material, grid, fixed, load, *, target, allowable_mpa, youngs_modulus_mpa, percentile, solver,
                     fields=None, member_region=None, member_volume_mm3=None, peak_limit_mpa=None):
        solve_info = {}
        try:
            if not acceptance.rigid_body_constrained(material, fixed):
                return dict(status="fail", reason="rigid_body_modes", message="剛体運動を拘束できない",
                            solver=None, solver_policy=solver)
            model, density, displacement, scale, relative = acceptance.solve_material(
                material, grid, fixed, load, youngs_modulus_mpa=youngs_modulus_mpa, solver=solver,
                solve_info=solve_info)
            region = member_region if member_region is not None else material
            rep = representative(spec, model, displacement, material, scale, region, float(grid.spacing))
            sf = float(stress.safety_factor(rep, allowable_mpa))
            if not math.isfinite(sf):
                raise RuntimeError("安全率が非有限")
            if fields is not None:
                energy = np.zeros(material.shape)
                cells = np.flatnonzero(material)
                if rank == "energy":
                    energy.ravel()[cells] = model.element_energy(displacement, cells)
                else:
                    faces = face_von_mises(model, displacement, material, scale, None, spec["elem"], all_faces=True)
                    energy = np.nan_to_num(np.nanmax(np.where(np.isfinite(faces), faces, -np.inf), axis=-1),
                                           nan=0.0, neginf=0.0, posinf=0.0)
                    energy = np.where(material, energy, 0.0)
                fields["element_energy"] = energy
            return dict(status="pass" if sf >= target else "fail", safety_factor=sf,
                        target_safety_factor=target, representative_mpa=rep, allowable_mpa=allowable_mpa,
                        youngs_modulus_mpa=youngs_modulus_mpa, percentile=percentile,
                        representative_rule=f"surfmeasure:{name}", member_volume_mm3=member_volume_mm3,
                        relative_residual=relative, solver=solve_info.get("solver", solver), solver_policy=solver,
                        evaluated_material_cells=int(material.sum()), density_rule="binary, active elements only")
        except Exception as error:
            return dict(status="unknown", reason="evaluation_error", error=f"{type(error).__name__}: {error}",
                        solver=solve_info.get("solver"), solver_policy=solver)

    acceptance.safety_check = safety_check


def install_origin_shift(fraction: float) -> None:
    """設計空間の格子の原点を要素サイズ × fraction だけ全軸の負の向きへずらし、(格子には両側に余白があるので形は切れない。雑音の見積もり用)。"""
    from duocad.topopt import design_space, voxelize

    original = design_space.grid_for_frame

    def grid_for_frame(box_lo, box_hi, **kwargs):
        g = original(box_lo, box_hi, **kwargs)
        shift = float(fraction) * float(g.spacing)
        return voxelize.Grid(origin=tuple(float(o) - shift for o in g.origin), spacing=g.spacing,
                             shape=tuple(int(n) for n in g.shape))

    design_space.grid_for_frame = grid_for_frame
