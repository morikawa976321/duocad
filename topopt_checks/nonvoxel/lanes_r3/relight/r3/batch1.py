"""r3/rescore1.py を一覧に沿って順に回す。 <python> batch1.py <k> <n>  (一覧の k 番目から n おきに)"""
import json, sys, traceback
from pathlib import Path
HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2]
sys.path.insert(0, str(HERE))
import rescore1

CASES = ("dilution120", "dilution300", "path600", "path3000")


def items():
    out = []
    for lane in sorted((LAB / "lanes").iterdir()):
        for sub in sorted(p for p in lane.iterdir() if p.is_dir() and p.name.startswith("submissions")):
            for c in CASES:
                p = sub / f"{c}.npz"
                if p.exists() and lane.name != "relight":
                    tag = lane.name + ("" if sub.name == "submissions" else "-" + sub.name.removeprefix("submissions").strip("_"))
                    out.append((tag, c, str(p)))
    for c in CASES[:3]:
        out.append(("NOCLIP-base", c, str(LAB / "ref" / "baseline_keepout" / f"A_{c}.npz")))
    return out


if __name__ == "__main__":
    todo = items()
    if "," in sys.argv[1]:  # 添字の一覧を直接指定
        todo = [todo[int(i)] for i in sys.argv[1].split(",")]
        k, n = 0, 1
    else:
        k, n = int(sys.argv[1]), int(sys.argv[2])
    if k == -1:
        print(len(todo)); [print(*t) for t in todo]; sys.exit()
    for tag, c, p in todo[k::n]:
        if (HERE / "scores" / f"{tag}_{c}.json").exists():
            continue
        sys.argv = ["rescore1.py", tag, c, p]
        try:
            rescore1.main()
        except Exception:
            traceback.print_exc()
