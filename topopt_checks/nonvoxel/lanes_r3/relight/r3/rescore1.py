"""1回目の提出物を、置けない所(tier A)で切り落としてから score2 で採点する。
使い方: <python> rescore1.py <tag> <case> <npz>   -> r3/clipped/<tag>_<case>.npz と r3/scores/<tag>_<case>.json
        tag が NOCLIP- で始まるときは切らずに採点(すでに除外つきで作った形)。
"""
import json, sys, time
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2]
sys.path.insert(0, str(LAB / "ref"))
sys.path.insert(0, str(HERE))
import keepout, score2  # noqa: E402


def clip_grown(case, vertices, faces, g=0.2):
    """keepout.clip と同じだが、除外域を各面 g mm だけ広げて切る。切り口が保持ボディの面と同一平面になると
    採点の finalize(float32 の縮退・自己交差の検査)が落ちるため(clip そのままだと levelset の path600 等が落ちた)。"""
    import manifold3d as m3
    man = m3.Manifold(m3.Mesh(vert_properties=np.asarray(vertices, np.float32), tri_verts=np.asarray(faces, np.uint32)))
    before = man.volume()
    for z in keepout.zones(case, "A"):
        if z[0] == "box":
            _, x0, x1, y0, y1, z0, z1 = z
            man -= m3.Manifold.cube((x1 - x0 + 2 * g, y1 - y0 + 2 * g, z1 - z0 + 2 * g)).translate((x0 - g, y0 - g, z0 - g))
        else:
            _, cx, cy, r, z0, z1 = z
            man -= m3.Manifold.cylinder(z1 - z0 + 2 * g, r + g, r + g, 128).translate((cx, cy, z0 - g))
    removed = before - man.volume()
    parts = man.decompose()
    keep = [p for p in parts if p.volume() >= 5.0]
    crumbs = sum(p.volume() for p in parts) - sum(p.volume() for p in keep)
    man = m3.Manifold.compose(keep)
    gm = man.to_mesh()
    return (np.asarray(gm.vert_properties, float)[:, :3], np.asarray(gm.tri_verts, np.int64),
            float(removed), float(crumbs), len(keep))


def main():
    tag, case, npz = [a for a in sys.argv[1:] if not a.startswith("--")][:3]
    d = np.load(npz)
    v, f = d["vertices"], d["faces"]
    noclip = tag.startswith("NOCLIP-")
    info = {"tag": tag, "case": case, "src": npz, "n_in": [len(v), len(f)]}
    t0 = time.perf_counter()
    if not noclip:
        # 切る前の違反量(0.5 mm 縮めた域)を score2 と同じ式で測る。score2 の許容(1 mm3)以下なら切らない
        # (manifold を通すだけで float32 の丸めが変わり、finalize の縮退・自己交差の検査に落ちる形があるため)
        before = score2.keepout_violation_mm3(case, v, f)
        info["keepout_before_mm3"] = before
        if before > 1.0:
            v2, f2, removed, crumbs, parts = clip_grown(case, v, f)
            info.update(clip_removed_mm3=removed, clip_crumbs_mm3=crumbs, clip_parts=parts)
            np.savez_compressed(HERE / "clipped" / f"{tag}_{case}.npz", vertices=v2, faces=f2)
            v, f = v2, f2
        else:
            info.update(clip_removed_mm3=0.0)
    score_and_save(tag, case, v, f, info, t0)


def score_and_save(tag, case, v, f, info, t0):
    r = score2.score2(case, v, f)
    r.update(info)
    r["total_seconds"] = round(time.perf_counter() - t0, 1)
    import mem
    r["peak_gb"] = round(mem.peak_gb(), 2)
    (HERE / "scores" / f"{tag}_{case}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(tag, case, "OK" if r["valid"] else "NG " + ",".join(r["reasons"])[:100], round(r.get("volume_mm3") or 0),
          r.get("safety_factor") and round(r["safety_factor"], 3), r.get("safety_factor_fine") and round(r["safety_factor_fine"], 3),
          r.get("min_width_mm") and round(r["min_width_mm"], 2), r.get("spacing_mm"), r.get("spacing_fine_mm"), flush=True)


if __name__ == "__main__":
    main()
