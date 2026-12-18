"""調整に使っていない新しい題材の登録。各担当の CASES へ実行時に足す(担当のファイルは書き換えない)。"""
import json
from pathlib import Path
_H = Path(__file__).resolve().parent; _P = _H / "cases4.json"
NEW = json.loads(_P.read_text(encoding="utf-8"))["cases"] if _P.exists() else {}   # 名前 -> dict(model, kw, load, …)
NEW.update({q.stem: json.loads(q.read_text(encoding="utf-8")) for q in sorted((_H / "rand").glob("*.json"))})


def register_tilt(T):
    T.KW.update({k: v["kw"] for k, v in NEW.items()}); orig = T.model_file
    T.model_file = lambda case, tier="A": NEW[case]["model"] if case in NEW else orig(case, tier)
