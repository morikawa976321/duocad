"""results/<case>.json(型と変数)から submissions/<case>.npz を作り直し、公式の採点にかける。

使い方: python cp/make_submissions.py [case ...](省略すると results/ にある全部)
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import frame as F  # noqa: E402
from models import MODELS  # noqa: E402

SCORE = (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref/score.py")


def main():
    names = sys.argv[1:] or sorted(p.stem for p in Path("results").glob("*.json"))
    Path("submissions").mkdir(exist_ok=True)
    for name in names:
        rec = json.loads((Path("results") / f"{name}.json").read_text(encoding="utf-8"))
        model = MODELS[rec["model"]]
        case = C.load_case(name)
        sp = F.Space(case)
        phi = model.field(sp, rec["v"], case.min_width)
        F.save_phi(sp, phi, Path("submissions") / f"{name}.npz")
        case.prob.cleanup()
        subprocess.run([sys.executable, SCORE, name, f"submissions/{name}.npz", "--json", f"results/{name}.score.json"],
                       check=True, stdout=subprocess.DEVNULL)
        s = json.loads(Path(f"results/{name}.score.json").read_text(encoding="utf-8"))
        print(name, "valid", s["valid"], s["reasons"], "vol", round(s.get("volume_mm3", 0)), "sf",
              s.get("safety_factor"), "tilt", s.get("sf_tilt15_worst"), "width", s.get("min_width_mm"))


if __name__ == "__main__":
    main()
