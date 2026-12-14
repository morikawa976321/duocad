"""材料を置けない所。提出物の切り落としと、今の方式への除外指定の両方がこの定義を使う。

tier A: 物理的に塞がる所(ボルトの通る穴、ボルト頭・ナットの座る範囲、固定端面の向こうの壁)。
tier B: A に、荷重面の前 4 mm(荷重を掛ける相手の居場所)を足したもの。

使い方:  <python> keepout.py baseline <case> <A|B>   今の方式を除外つきで回して採点
         <python> keepout.py clip <A|B> <jobs>        全提出物を切り落として採点
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REF = Path(__file__).resolve().parent
LAB = REF.parent
sys.path.insert(0, str(REF))
CASES = ("dilution120", "dilution300", "path600", "path3000")

# ("cyl", cx, cy, r, z0, z1) は軸が z。("box", x0, x1, y0, y1, z0, z1)
ZONES = {
    "dilution": {
        "A": [("cyl", 12, 12, 4, -30, 40), ("cyl", 12, 12, 8, 12, 40), ("cyl", 12, 12, 8, -30, 0)],
        "L": [("box", 60, 70, 7, 17, 12, 40)],  # 上へ抜く(閉じた空洞にしない)
    },
    "path": {
        "A": [("box", -30, 0, -30, 50, -30, 70), ("box", 60, 90, -30, 50, -30, 70)],
        "L": [("box", 42, 52, -30, 50, 26, 30)],  # 左右へ抜く(閉じた空洞にしない)
    },
}


def zones(case: str, tier: str):
    z = ZONES["dilution" if case.startswith("dilution") else "path"]
    return z["A"] + (z["L"] if tier == "B" else [])


def clip(case: str, tier: str, vertices, faces):
    """除外域を引く。戻りは (頂点, 面, 引いた体積, 捨てた小片の体積, 残った塊の数)。"""
    import manifold3d as m3

    man = m3.Manifold(m3.Mesh(vert_properties=np.asarray(vertices, np.float32), tri_verts=np.asarray(faces, np.uint32)))
    before = man.volume()
    for z in zones(case, tier):
        if z[0] == "box":
            _, x0, x1, y0, y1, z0, z1 = z
            man -= m3.Manifold.cube((x1 - x0, y1 - y0, z1 - z0)).translate((x0, y0, z0))
        else:
            _, cx, cy, r, z0, z1 = z
            man -= m3.Manifold.cylinder(z1 - z0, r, r, 128).translate((cx, cy, z0))
    removed = before - man.volume()
    parts = man.decompose()
    keep = [p for p in parts if p.volume() >= 5.0]
    crumbs = sum(p.volume() for p in parts) - sum(p.volume() for p in keep)
    man = m3.Manifold.compose(keep)
    g = man.to_mesh()
    return (np.asarray(g.vert_properties, float)[:, :3], np.asarray(g.tri_verts, np.int64),
            float(removed), float(crumbs), len(keep))


def use_excludes(case: str, tier: str) -> None:
    """採点の題材を、除外ソリッドを足したモデルに差し替える。引き算は製品の finalize が行う。"""
    import score

    model, kw = score.CASES[case]
    model = model.split("__ko")[0].removesuffix(".json") + ".json"
    name = f"{model[:-5]}__ko{tier}_{case}.json"
    path = score.REPO / "models" / name
    if not path.exists():
        temp = path.with_suffix(f".{os.getpid()}.tmp")
        shutil.copy2(score.REPO / "models" / model, temp)
        add_excludes(temp, case, tier)
        temp.replace(path)
    score.CASES[case] = (name, kw)


def clip_one(job):
    tag, case, npz, tier = job
    import score

    d = np.load(npz)
    use_excludes(case, tier)
    r = score.score(case, d["vertices"], d["faces"])
    before = json.loads((REF / "rescored" / f"{tag}_{case}_667.json").read_text(encoding="utf-8")).get("volume_mm3")
    r["removed_mm3"] = before - r["volume_mm3"] if before and r.get("volume_mm3") else None
    (REF / "rescored" / f"{tag}_{case}_keepout{tier}.json").write_text(
        json.dumps(r, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return tag, case, r


def line(tag, case, r, extra=""):
    print(tag, case, "OK" if r["valid"] else "NG " + ",".join(r["reasons"])[:90], round(r.get("volume_mm3") or 0),
          r.get("safety_factor") and round(r["safety_factor"], 3), r.get("spacing_mm"), extra, flush=True)


def run_clip(tier: str, jobs: int) -> None:
    todo = []
    for lane in sorted((LAB / "lanes").iterdir()):
        for sub, tag in (("submissions", lane.name), ("submissions_tilt", lane.name + "-tilt")):
            todo += [(tag, c, str(lane / sub / f"{c}.npz"), tier) for c in CASES if (lane / sub / f"{c}.npz").exists()]
    print(len(todo), "jobs", flush=True)
    with cf.ProcessPoolExecutor(jobs) as ex:
        for fut in cf.as_completed([ex.submit(clip_one, j) for j in todo]):
            tag, case, r = fut.result()
            line(tag, case, r, f"removed={r['removed_mm3']}")


def add_excludes(model_path: Path, case: str, tier: str) -> None:
    """除外域のボディを作って除外ソリッドに指定する操作を、モデルの操作ログの末尾に足す。"""
    doc = json.loads(model_path.read_text(encoding="utf-8"))
    ops = doc["operations"]

    def add(verb, args):
        ops.append({"seq": ops[-1]["seq"] + 1, "verb": verb, "args": args, "provenance": None})

    ids = []
    for i, z in enumerate(zones(case, tier)):
        sketch, body = f"sketch-keepout{i:02d}", f"body-keepout{i:02d}"
        add("sketch_create", {"sketch_id": sketch, "plane": {"kind": "base", "name": "XY", "provenance": None}})
        base = {"sketch_id": sketch, "entity_id": f"entity-keepout{i:02d}"}
        if z[0] == "box":
            _, x0, x1, y0, y1, z0, z1 = z
            add("add_rectangle", dict(base, kind="rectangle",
                                      params={"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0, "angle": 0.0}))
        else:
            _, cx, cy, r, z0, z1 = z
            add("add_circle", dict(base, kind="circle", params={"cx": cx, "cy": cy, "diameter": 2 * r}))
        add("extrude", {"regions": [{"sketch": sketch, "index": 1, "provenance": None}], "distance": z1 - z0,
                        "mode": "new", "body_id": body})
        if z0:
            add("move_body", {"bodies": [body], "mode": "translate", "dx": 0.0, "dy": 0.0, "dz": z0, "copy": False,
                              "created": []})
        ids.append(body)
    add("set_exclude_bodies", {"bodies": ids, "previous": []})
    model_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def run_baseline(case: str, tier: str) -> None:
    import score as referee
    from bench_common import NullEvents
    from duocad import kernel, optimize_pipeline, optimize_run
    from duocad.session import Session

    model, kw = referee.CASES[case]
    out_dir = REF / "baseline_keepout"
    out_dir.mkdir(exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix="duocad-keepout-"))
    try:
        (temp / "models").mkdir()
        (temp / "export").mkdir()
        shutil.copy2(referee.REPO / "models" / model, temp / "models" / model)
        session = Session(kernel.DEFAULT_DEVIATION, models_dir=temp / "models", exports_dir=temp / "export")
        add_excludes(temp / "models" / model, case, tier)
        session.open_document(model)
        doc = session.document
        assert len(doc.optimize.exclude_bodies) == len(zones(case, tier)), doc.optimize.exclude_bodies
        for item in doc.optimize.loads:
            item["magnitude"] = float(item["magnitude"]) * kw["load_scale"]
        opts = optimize_run.OptimizeOptions(target_safety_factor=referee.TARGET_SF,
                                            element_size_mm=kw["element_size_mm"], min_width_mm=kw["min_width_mm"])
        t0 = time.perf_counter()
        result = optimize_pipeline.execute(doc, opts, events=NullEvents())
        seconds = time.perf_counter() - t0
        if result["state"] != "done":
            raise SystemExit(f"state={result['state']}: {result.get('warning')}")
        mesh = doc.get_body(result["body_id"]).mesh
        vertices = np.asarray(mesh.positions, float).reshape(-1, 3)
        faces = np.asarray(mesh.indices, np.int64).reshape(-1, 3)
        np.savez_compressed(out_dir / f"{tier}_{case}.npz", vertices=vertices, faces=faces)
        scored = referee.score(case, vertices, faces)
        # 切り落としで体積が減らなければ、除外が探索に効いている
        scored["removed_by_clip_mm3"] = clip(case, tier, vertices, faces)[2]
        scored.update(search_seconds=round(seconds, 1), evaluations=result.get("evaluations"),
                      warning=result.get("warning"))
        (out_dir / f"{tier}_{case}.json").write_text(
            json.dumps(scored, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
        line("baseline-" + tier, case, scored, f"clip_removes={scored['removed_by_clip_mm3']:.0f} search={seconds:.0f}s")
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1] == "clip":
        run_clip(sys.argv[2], int(sys.argv[3]))
    else:
        run_baseline(sys.argv[2], sys.argv[3])
