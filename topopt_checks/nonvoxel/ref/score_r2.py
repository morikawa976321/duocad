"""2回目の提出物を score2 で測り直す。使い方: <python> score_r2.py <並列数> <lane>:<case> ...

結果は rescored/r2_<lane>_<case>.json。
"""
import concurrent.futures as cf
import json
import pathlib
import sys

REF = pathlib.Path(__file__).resolve().parent
LAB = REF.parent


def one(job):
    lane, case = job.split(":")
    import numpy as np

    import score2

    d = np.load(LAB / "lanes" / lane / "submissions2" / f"{case}.npz")
    r = score2.score2(case, d["vertices"], d["faces"])
    (REF / "rescored" / f"r2_{lane}_{case}.json").write_text(
        json.dumps(r, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    keys = ("valid", "volume_mm3", "safety_factor", "safety_factor_fine", "spacing_mm", "spacing_fine_mm",
            "width_status", "safety_factor_tilt", "keepout_mm3", "reasons", "seconds")
    return job, {k: r.get(k) for k in keys if k in r}, sorted(r)


if __name__ == "__main__":
    with cf.ProcessPoolExecutor(int(sys.argv[1]), max_tasks_per_child=1) as ex:
        for fut in cf.as_completed([ex.submit(one, j) for j in sys.argv[2:]]):
            job, short, names = fut.result()
            print(job, json.dumps(short, ensure_ascii=False, default=float), flush=True)
    print("keys:", names)
