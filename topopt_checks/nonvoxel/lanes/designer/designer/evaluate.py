"""採点と同じ手順で完成形の安全率を測り、応力の高い所の位置も返す（設計者が形を直す手がかり）。

採点（ref/score.py）と同じ finalize・格子・部材域・上位 4mm² の規則で測る。違うのは、ピークの場所を
まとめて返すことと、傾き・幅を省けること。最後の判定は必ず ref/score.py で行う。
"""
from __future__ import annotations

import math
import sys
import time

import numpy as np

LAB = (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref")
sys.path.insert(0, LAB)
import score  # noqa: E402  (ref/repo を sys.path に入れる)
from bench_common import evaluate_off_axis_sf  # noqa: E402
from duocad.topopt import acceptance, anchor, final_check, final_width, finalize, stress, voxelize  # noqa: E402


class Case:
    def __init__(self, name: str):
        self.name = name
        self.prob = score.load_case(name)
        self.cond = self.prob.prepared.conditions
        self.space = self.prob.prepared.space
        self.grid = self.space.grid

    def close(self):
        self.prob.cleanup()

    def finalize(self, v, f):
        v, f = finalize.finalize(np.asarray(v, float), np.asarray(f, np.int64), self.prob.keep_shapes,
                                 self.prob.exclude_shapes)
        return np.asarray(v, float), np.asarray(f, np.int64)

    def analyze(self, v, f, *, factor=3, tilt=False, width=False, hot=6):
        t0 = time.perf_counter()
        out = {}
        v, f = self.finalize(v, f)
        checks = finalize.final_mesh_checks(v, f)
        out["volume"] = float(checks["volume_mm3"])
        out["failed"] = list(checks["failed"]) + (["cavities"] if checks["cavities"] else [])
        grid, cond = self.grid, self.cond
        h = float(grid.spacing)
        soup = voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), dtype=np.int64))
        coarse = voxelize.occupancy(soup, grid, allow_empty=True)[0]
        from scipy import ndimage
        allowed = self.space.mask | cond.keep_cells
        out["outside"] = int((coarse & ~ndimage.binary_dilation(allowed, iterations=1)).sum())
        lo, hi = final_check._crop(grid, v)
        fine = voxelize.Grid(origin=tuple(float(o) + h * int(i) for o, i in zip(grid.origin, lo)),
                             spacing=h / factor, shape=tuple(int(n) * factor for n in hi - lo))
        material = voxelize.occupancy(soup, fine, allow_empty=True)[0]
        table = anchor.build_anchors(self.space.soup, fine, allowed_nodes=acceptance.active_nodes(material))
        report, fixed, load = acceptance.condition_check(material, table, cond.fixed_faces, cond.load_faces,
                                                         cond.forces)
        out["conditions"] = report["status"]
        nodes = [anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]
        layer = final_check._refine_cells(stress.boundary_layer_cells(grid.shape, np.concatenate(nodes)), lo, hi, factor)
        keep = final_check._refine_cells(cond.keep_cells, lo, hi, factor)
        region = material & ~layer & ~keep
        solver = "matrix_free" if material.sum() > 90_000 else cond.solver
        model, _d, disp, scale, _rel = acceptance.solve_material(
            material, fine, fixed, load, youngs_modulus_mpa=cond.youngs_modulus_mpa, solver=solver)
        faces = stress.exposed_face_von_mises(model, disp, material, scale, cells=region)
        valid = np.isfinite(faces)
        vals = faces[valid]
        top = final_check.top_area_value(vals, final_check.TOP_AREA_MM2, fine.spacing)
        out["top_mpa"] = top * final_check.coarse_penalty(fine.spacing)
        out["sf"] = float(cond.allowable_mpa / out["top_mpa"])
        # 面中心の位置
        idx = np.argwhere(valid)
        c = [fine.centers_1d(a) for a in range(3)]
        pos = np.stack([c[a][idx[:, a]] for a in range(3)], 1)
        half = 0.5 * fine.spacing
        ax = idx[:, 3] // 2
        sgn = np.where(idx[:, 3] % 2 == 0, -1.0, 1.0)
        pos[np.arange(len(pos)), ax] += sgn * half
        order = np.argsort(vals)[::-1]
        spots = []
        for k in order:
            if vals[k] < 0.6 * top:
                break
            p = pos[k]
            if all(np.linalg.norm(p - s[0]) > 4.0 for s in spots):
                spots.append((p, vals[k]))
                if len(spots) >= hot:
                    break
        out["hot"] = [(tuple(np.round(p, 1)), round(float(s), 1)) for p, s in spots]
        # 応力の低い材料（削れる所の目安）: 部材域セルの体積のうち、面応力 < 0.25*top の割合
        cell_vm = np.nanmax(np.where(valid, faces, -np.inf), axis=3)
        surf = np.isfinite(cell_vm) & (cell_vm > -np.inf)
        out["low_surface_frac"] = float((cell_vm[surf] < 0.25 * top).mean()) if surf.any() else None
        if tilt:
            off = evaluate_off_axis_sf(v, f, self.prob, coarse)
            out["tilt15"] = off.get("worst_tilted_sf")
        if width:
            mw = self.prob.resolved.min_width
            w = final_width.measure(v, f, spacing=grid.spacing, required_mm=float(mw.requested_mm))
            out["min_width"] = w["min_width_mm"]
            out["thin_points"] = w["thin_points"]
            out["thin_at"] = [round(c, 1) for c in (w["thinnest_point_mm"] or [])]
        out["sec"] = round(time.perf_counter() - t0, 1)
        return out


def fmt(r: dict) -> str:
    s = f"vol={r['volume']:.0f} sf={r['sf']:.2f} top={r['top_mpa']:.1f}"
    if r.get("tilt15") is not None:
        s += f" tilt={r['tilt15']:.2f}"
    if "min_width" in r:
        s += f" w={r['min_width']:.1f}({r['thin_points']})@{r.get('thin_at')}"
    if r["failed"] or r["outside"] or r["conditions"] != "pass":
        s += f" FAIL{r['failed']} out={r['outside']} cond={r['conditions']}"
    s += f" low={r['low_surface_frac']:.2f} [{r['sec']}s]\n   hot: " + "; ".join(f"({p[0]:.1f},{p[1]:.1f},{p[2]:.1f}):{v}" for p, v in r["hot"])
    return s
