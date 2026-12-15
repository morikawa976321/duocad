"""全提出物と基準を測り直す。使い方: <python> rescore_all.py <spacing_mm> <jobs>"""
import concurrent.futures as cf
import json, pathlib, sys

REF = pathlib.Path(__file__).resolve().parent
LAB = REF.parent
CASES = ("dilution120", "dilution300", "path600", "path3000")


def one(job):
    tag, case, npz, spacing = job
    import numpy as np
    import score
    score.final_check.MEASURE_SPACING_MM = spacing
    d = np.load(npz)
    r = score.score(case, d["vertices"], d["faces"])
    (REF / "rescored" / f"{tag}_{case}_{int(round(spacing * 1000))}.json").write_text(
        json.dumps(r, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return tag, case, r


if __name__ == "__main__":
    spacing, jobs = float(sys.argv[1]), int(sys.argv[2])
    todo = [("baseline", c, str(REF / "baseline" / f"{c}.npz"), spacing) for c in CASES]
    for lane in sorted((LAB / "lanes").iterdir()):
        for sub, tag in (("submissions", lane.name), ("submissions_tilt", lane.name + "-tilt")):
            todo += [(tag, c, str(lane / sub / f"{c}.npz"), spacing) for c in CASES if (lane / sub / f"{c}.npz").exists()]
    print(len(todo), "jobs", flush=True)
    with cf.ProcessPoolExecutor(jobs) as ex:
        for fut in cf.as_completed([ex.submit(one, j) for j in todo]):
            tag, case, r = fut.result()
            print(tag, case, "OK" if r["valid"] else "NG " + ",".join(r["reasons"])[:80], round(r.get("volume_mm3") or 0),
                  r.get("safety_factor") and round(r["safety_factor"], 3), flush=True)
