"""repair.py を一覧に沿って回し、直した形を score2 で採点する。
<python> repair_batch.py <tag>:<case>:<mode>[:shrink] ...     (tag は rescore1 の tag。r3/clipped/ があればそれを、無ければ提出物を入力にする)
出力: r3/out/rep-<tag>-<mode>_<case>.npz と .json、採点は r3/scores/rep-<tag>-<mode>_<case>.json"""
import json, sys, time, traceback
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2]
sys.path.insert(0, str(HERE))
import batch1, rescore1, repair  # noqa: E402


def src_of(tag, case):
    if tag.startswith("cao3"):
        return str(HERE / "out" / "cao3" / f"{case}.npz")
    c = HERE / "clipped" / f"{tag}_{case}.npz"
    sj = HERE / "scores" / f"{tag}_{case}.json"
    clipped = c.exists()
    if sj.exists():  # 切る前の違反が許容(1 mm3)以下なら、切っていない提出物をそのまま使う(manifold を通すと finalize に落ちる形がある)
        clipped = clipped and json.loads(sj.read_text(encoding="utf-8")).get("keepout_before_mm3", 0.0) > 1.0
    if clipped:
        return str(c)
    if tag.startswith("NOCLIP-base"):
        return str(LAB / "ref" / "baseline_keepout" / f"A_{case}.npz")
    for t, cs, p in batch1.items():
        if t == tag and cs == case:
            return p
    raise SystemExit(f"入力が無い: {tag} {case}")


def one(spec):
    parts = spec.split(":")
    tag, case, mode = parts[:3]
    shrink = len(parts) > 3 and parts[3] == "shrink"
    name = f"rep-{tag}-{mode}{'-s' if shrink else ''}"
    out = HERE / "out" / f"{name}_{case}.npz"
    if (HERE / "scores" / f"{name}_{case}.json").exists():
        return
    t0 = time.perf_counter()
    argv = ["repair.py", case, src_of(tag, case), str(out), "--mode", mode] + (["--shrink"] if shrink else [])
    sys.argv = argv
    print("==", spec, flush=True)
    repair.main()
    if not out.exists():
        print("repair failed", spec, flush=True)
        (HERE / "scores" / f"{name}_{case}.json").write_text(json.dumps(dict(tag=name, case=case, reasons=["repair_failed"], valid=False)), encoding="utf-8")
        return
    d = np.load(out)
    info = {"tag": name, "case": case, "src": argv[2], "repair": json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))}
    rescore1.score_and_save(name, case, d["vertices"], d["faces"], info, t0)


def score_idx(i):
    t, c, p = batch1.items()[i]
    if (HERE / "scores" / f"{t}_{c}.json").exists():
        return
    sys.argv = ["rescore1.py", t, c, p]
    rescore1.main()


if __name__ == "__main__":
    # r3/extra_specs.txt があれば、その行(1行1仕様)を引数の前に足す。待ち行列に入れずに、走行中の job の枠で回すための口
    # (出力があれば one() が飛ばすので、同じ仕様を重ねて書いても二重には走らない)
    extra_file = HERE / "extra_specs.txt"
    extra = [l.strip() for l in extra_file.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")] if extra_file.exists() else []
    for spec in extra + sys.argv[1:]:
        try:
            if spec.startswith("idx:"):
                score_idx(int(spec[4:]))
            else:
                one(spec)
        except Exception:
            traceback.print_exc()
