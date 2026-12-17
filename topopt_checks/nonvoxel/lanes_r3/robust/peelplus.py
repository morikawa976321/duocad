"""今の方式に、傾いた荷重(円錐)と最小幅の球を同時に入れて形を作る。格子の原点もずらせる。lanes/tilt の .venv で走らせる。

    python peelplus.py <case> <tag> [--shift dx dy dz] [--alpha 10] [--target 2.0] [--no-ball]

出力 out/<tag>.npz(完成形)、out/<tag>_raw.npz(球を足す前)、out/<tag>.json。--alpha 0 --no-ball は製品そのまま。
"""
from __future__ import annotations
import argparse, json, shutil, sys, tempfile, time
from pathlib import Path
import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tilt" / "r3")); sys.path.insert(0, str(HERE))
import tiltlib as T  # noqa: E402
sys.path.append(str(T.LAB / "ref"))
import cases4  # noqa: E402
cases4.register_tilt(T)
import cone, keepout, width4, fixmem  # noqa: E402
fixmem.install()
import manifold3d as m3  # noqa: E402
from duocad import kernel, optimize_pipeline, optimize_run  # noqa: E402
from duocad.session import Session  # noqa: E402
from duocad.topopt import design_space as ds, finalize, voxelize as vx  # noqa: E402

OUT = HERE / "out"


def man(v, f):
    return m3.Manifold(m3.Mesh(vert_properties=np.asarray(v, np.float32, order="C"), tri_verts=np.asarray(f, np.uint32, order="C")))


def push_from_walls(centers, radius, exclude_shapes, spacing=0.4):
    """球の中心を、置けない所の表面から半径以上離れるまで、最寄りの壁の反対へ動かす。"""
    if not exclude_shapes or not len(centers):
        return centers
    lo, hi = centers.min(0) - 2.5 * radius, centers.max(0) + 2.5 * radius
    grid = vx.Grid(origin=tuple(lo), spacing=spacing, shape=tuple(int(n) for n in np.ceil((hi - lo) / spacing)))
    occ = np.zeros(grid.shape, bool)
    for s in exclude_shapes:
        v, f = finalize.tessellate_body(s)[:2]
        occ |= vx.occupancy(vx.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f), face_index=np.zeros(len(f), np.int64)), grid, allow_empty=True)[0]
    if not occ.any():
        return centers
    near = ndimage.distance_transform_edt(~occ, return_distances=False, return_indices=True)
    out = centers.copy()
    for _ in range(6):
        i = np.clip(np.floor((out - lo) / spacing).astype(int), 0, np.array(grid.shape) - 1)
        p = lo + (near[:, i[:, 0], i[:, 1], i[:, 2]].T + 0.5) * spacing
        d = out - p; n = np.linalg.norm(d, axis=1); gap = n - 0.5 * spacing
        m = (gap < radius) & (n > 1e-9)
        if not m.any():
            break
        out[m] += d[m] / n[m, None] * (radius - gap[m] + 0.05)[:, None]
    return out


def fix_width(prob, v, f, rounds=4):
    req, sp = float(prob.resolved.min_width.requested_mm), float(prob.prepared.space.grid.spacing)
    r = 0.5 * req + 0.30
    cur, rec = man(v, f), []
    for k in range(rounds + 1):
        g = cur.to_mesh()
        fv, ff = finalize.finalize(np.asarray(g.vert_properties, float)[:, :3], np.asarray(g.tri_verts, np.int64), prob.keep_shapes, prob.exclude_shapes)
        w, c, h = width4.medial_widths(fv, ff, sp, req)
        thin = w < req - 0.5 * h
        rec.append(dict(round=k, volume=float(man(fv, ff).volume()), thin=int((w < req - h).sum()), thin_strict=int(thin.sum()), min=float(w.min())))
        print("width", rec[-1], flush=True)
        if not thin.any() or k == rounds:
            return fv, ff, rec
        pts = np.unique(np.round(c[thin]), axis=0).astype(float)
        pts = np.unique(np.round(push_from_walls(pts, r, prob.exclude_shapes), 2), axis=0)
        cur = m3.Manifold.batch_boolean([cur] + [m3.Manifold.sphere(r, 24).translate(tuple(p)) for p in pts], m3.OpType.Add)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("case"); ap.add_argument("tag")
    ap.add_argument("--shift", type=float, nargs=3, default=(0.0, 0.0, 0.0)); ap.add_argument("--alpha", type=float, default=10.0)
    ap.add_argument("--target", type=float, default=2.0); ap.add_argument("--no-ball", action="store_true"); ap.add_argument("--factor", type=float, default=None); a = ap.parse_args()
    own = a.case in cases4.NEW            # 新しい題材は、置けない所をモデルが自分で持っている
    kw = T.KW[a.case]; model = cases4.NEW[a.case]["model"] if own else T.MODELS["dilution" if a.case.startswith("dilution") else "path"] + ".json"
    if a.alpha > 0: cone.install(a.alpha, energy="nominal", solver="pardiso", n_az=8)
    orig = ds.grid_for_frame

    def patched(lo, hi, **k):
        g = orig(lo, hi, **k)
        return g if not any(a.shift) else vx.Grid(origin=tuple(float(o) - s for o, s in zip(g.origin, a.shift)), spacing=float(g.spacing), shape=tuple(int(n) + 1 for n in g.shape))
    temp = Path(tempfile.mkdtemp(prefix="duocad-final-")); info = dict(case=a.case, tag=a.tag, shift=list(a.shift), alpha=a.alpha, target=a.target, ball=not a.no_ball)
    try:
        (temp / "models").mkdir(); (temp / "export").mkdir(); shutil.copy2(T.LANE / "models" / model, temp / "models" / model)
        if not own: keepout.add_excludes(temp / "models" / model, a.case, "A")
        s = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export"); s.open_document(model); doc = s.document
        for it in doc.optimize.loads: it["magnitude"] = float(it["magnitude"]) * kw["load_scale"]
        opts = optimize_run.OptimizeOptions(target_safety_factor=a.target, element_size_mm=kw["element_size_mm"], min_width_mm=kw["min_width_mm"], **({} if a.factor is None else dict(search_target_factor=a.factor)))
        t0 = time.perf_counter(); ds.grid_for_frame = patched
        try: res = optimize_pipeline.execute(doc, opts, events=T.NullEvents())
        finally: ds.grid_for_frame = orig
        info.update(state=res["state"], search_seconds=round(time.perf_counter() - t0, 1), evaluations=res.get("evaluations"), warning=res.get("warning"), termination=res.get("termination"),
                    material_mm3=res.get("material_mm3"), final_sf=res.get("final_safety_factor"))
        if res["state"] == "done":
            m = doc.get_body(res["body_id"]).mesh; v, f = np.asarray(m.positions, float).reshape(-1, 3), np.asarray(m.indices, np.int64).reshape(-1, 3)
            if not a.no_ball:
                np.savez_compressed(OUT / f"{a.tag}_raw.npz", vertices=v, faces=f); t1 = time.perf_counter(); prob = T.load_case(a.case, None if own else "A")
                try: v, f, info["width"] = fix_width(prob, v, f)
                finally: prob.cleanup()
                info["ball_seconds"] = round(time.perf_counter() - t1, 1)
            np.savez_compressed(OUT / f"{a.tag}.npz", vertices=v, faces=f)
        (OUT / f"{a.tag}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=float), encoding="utf-8"); print(json.dumps(info, ensure_ascii=False, default=float), flush=True)
    finally: shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()
