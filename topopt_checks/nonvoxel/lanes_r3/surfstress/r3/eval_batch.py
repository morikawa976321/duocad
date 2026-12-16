"""shape_eval.py を条件ごとに順に走らせる(順番待ちを1回で済ませるため)。

    python r3/eval_batch.py path600:A:2,6,9 dilution120:A:3,6,8 ...      仕様 = case:ko(A か -):picks
合格形の記録は r3/out/base_<tag>_accepted.npz、出力は r3/out/eval_<case>.jsonl(追記。済んだ添字は飛ばす)。
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TAG = {"path600": "base_path600", "dilution120": "base_dil120", "dilution300": "base_dil300", "path3000": "base_path3000"}

for spec in sys.argv[1:]:
    case, ko, picks = spec.split(":")
    cmd = [sys.executable, str(HERE / "shape_eval.py"), "--case", case, "--rec", str(HERE / "out" / f"{TAG[case]}_accepted.npz"),
           "--pick", picks, "--out", str(HERE / "out" / f"eval_{case}.jsonl")]
    if ko != "-":
        cmd += ["--ko", ko]
    print("eval", spec, flush=True)
    subprocess.run(cmd, cwd=str(HERE.parent), check=False)

import worker  # noqa: E402

sys.path.insert(0, str(HERE))
worker.loop("w1", 45.0)
