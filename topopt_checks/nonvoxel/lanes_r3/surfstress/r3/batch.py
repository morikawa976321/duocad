"""run_search.py を仕様の並びで順に走らせる(1つの仕事の中で。順番待ちを何度もくぐらないため)。再実行すると済んだ仕様は飛ばす。

    python r3/batch.py dilution120:A:ctr:1.8 path600:A:h8c-q1:1.4:energy:  ...
仕様 = case:ko(A か -):measure:factor[:rank[:max_evals]]
タグ = r_<case>_<measure>_f<factor>[_<rank>][_cap<N>]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"


def tag_of(case, measure, factor, rank, cap):
    t = f"r_{case}_{measure}_f{factor:g}"
    if rank != "energy":
        t += f"_{rank}"
    if cap:
        t += f"_cap{cap}"
    return t


def main() -> int:
    for spec in sys.argv[1:]:
        parts = spec.split(":")
        case, ko, measure, factor = parts[0], parts[1], parts[2], float(parts[3])
        rank = parts[4] if len(parts) > 4 and parts[4] else "energy"
        cap = int(parts[5]) if len(parts) > 5 and parts[5] else None
        tag = tag_of(case, measure, factor, rank, cap)
        if (OUT / f"{tag}.json").exists() and ((OUT / f"{tag}_score2.json").exists() or not (OUT / f"{tag}.npz").exists()):
            print("skip", tag, flush=True)
            continue
        cmd = [sys.executable, str(HERE / "run_search.py"), "--case", case, "--tag", tag, "--measure", measure,
               "--factor", str(factor), "--rank", rank]
        if ko not in ("-", ""):
            cmd += ["--ko", ko]
        if cap:
            cmd += ["--max-evals", str(cap)]
        print("run", tag, flush=True)
        subprocess.run(cmd, cwd=str(HERE.parent), check=False)
    return 0


if __name__ == "__main__":
    main()
    import os

    if not os.environ.get("SURF_IN_WORKER"):
        sys.path.insert(0, str(HERE))
        import worker

        worker.loop("w2", 45.0)
