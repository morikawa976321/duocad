"""比べる6形(今の方式の除外つき A_*、レベルセット2回目の submissions2)の条件と finalize 後の形を out/ に書く。"""
import sys
from pathlib import Path

import dump_case

LAB = Path(r"<lab>")
OUT = Path(__file__).resolve().parent / "out"
todo = [("dilution120", LAB / "ref/baseline_keepout/A_dilution120.npz", "case_dil120_A"),
        ("dilution300", LAB / "ref/baseline_keepout/A_dilution300.npz", "case_dil300_A"),
        ("path600", LAB / "ref/baseline_keepout/A_path600.npz", "case_path600_A"),
        ("dilution120", LAB / "lanes/levelset/submissions2/dilution120.npz", "case_dil120_L2"),
        ("dilution300", LAB / "lanes/levelset/submissions2/dilution300.npz", "case_dil300_L2"),
        ("path600", LAB / "lanes/levelset/submissions2/path600.npz", "case_path600_L2"),
        ("dilution120", LAB / "lanes/levelset/submissions/dilution120.npz", "case_dil120_L1"),
        ("dilution300", LAB / "lanes/levelset/submissions/dilution300.npz", "case_dil300_L1")]
for case, shape, name in todo:
    if (OUT / f"{name}.npz").exists() and name == "case_dil120_A":
        continue
    dump_case.main(case, str(shape), str(OUT / f"{name}.npz"))
