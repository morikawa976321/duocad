"""骨組み配置の2回目(groundstructure/gs2/run.py)を、新しい題材で回す。担当のファイルは書き換えず、実行時に題材表と
置けない所の手書きの座標(core.zone_mask)だけを差し替える。lanes/groundstructure の .venv で、wrap.py gs から呼ぶ。

    <groundstructure の python> wrap.py gs <case> <出力.npz> <未使用>

設定は gs2/run.py の既定のまま。形が出たら out/<tag>.npz と out/<tag>.json(state=done)、出なかった・例外で止まったら
理由を out/<tag>.json(state=fail)に残す。途中の場・ログは work/<tag>/。
"""
import importlib.util, json, shutil, sys, time, traceback
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; OUT = HERE / "out"; WORK = HERE / "work"
GSL = LAB / "lanes" / "groundstructure"; GS2 = GSL / "gs2"
sys.path.insert(0, str(HERE))
import cases4                                  # noqa: E402
spec = importlib.util.spec_from_file_location("gs2_run", GS2 / "run.py"); gsrun = importlib.util.module_from_spec(spec); spec.loader.exec_module(gsrun)   # sys.path へ gs2・gs を足し、gs2/core.py を読む
core = gsrun.core

_zone_mask = core.zone_mask


def _zones(name, X, Y, Z, margin, with_load_front=True):
    """新しい題材に手書きの除外域は無い(zone_mask は題材名が hanger90 以外だと path の座標を返してしまう)。置けない所は、
    load_case が既にモデルの除外ソリッドから作る(domain はソリッドを 1 セル膨らませた外、LP の候補棒は中心がソリッドの中のセルを避ける。hanger90 と同じ処理)。"""
    return np.zeros(X.shape, bool) if name in cases4.NEW else _zone_mask(name, X, Y, Z, margin, with_load_front)


def register():
    core.zone_mask = _zones
    for k, v in cases4.NEW.items():
        core.CASES[k] = (v["model"], v["kw"])


def ensure_model(case):
    m = cases4.NEW[case]["model"]; dst = GSL / "models" / m
    if not dst.exists() or dst.read_bytes() != (HERE / "models" / m).read_bytes():   # 題材を作り直したときは写し直す
        tmp = dst.with_suffix(f".{__import__('os').getpid()}.tmp"); shutil.copy2(HERE / "models" / m, tmp); tmp.replace(dst)


def write(tag, d):
    (OUT / f"{tag}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def main(case, npz):
    npz = Path(npz); tag = npz.stem; OUT.mkdir(exist_ok=True); wd = WORK / tag; wd.mkdir(parents=True, exist_ok=True)
    info = dict(case=case, tag=tag, method="gs")
    t0 = time.perf_counter(); res = wd / f"{tag}.npz"
    try:
        if case not in cases4.NEW: raise KeyError(f"題材 {case} が cases4.NEW に無い")
        ensure_model(case); register(); gsrun.OUT = wd
        for p in (res, res.with_suffix(".json")): p.unlink(missing_ok=True)
        sys.argv = ["run.py", case, "--out", str(res)]
        gsrun.main()
        s = json.loads(res.with_suffix(".json").read_text(encoding="utf-8")) if res.with_suffix(".json").exists() else {}
        s.pop("history", None); s.pop("args", None)
        info.update(gs=s, search_seconds=round(time.perf_counter() - t0, 1))
        if not res.exists():
            log = (wd / f"{tag}.log").read_text(encoding="utf-8").splitlines() if (wd / f"{tag}.log").exists() else []
            raise RuntimeError("合格する形が無かった(採点と同じ手順で 0.67/0.5 mm の安全率 2.0 と最小幅を満たすオフセットが見つからない)。ログ末尾: " + " / ".join(log[-3:]))
        shutil.copy2(res, npz); write(tag, dict(info, state="done"))
        print("gs done", tag, s, flush=True)
    except Exception as e:   # 方式が途中で例外を出して止まったのは、その方式の結果として残す
        traceback.print_exc(); tb = traceback.extract_tb(e.__traceback__)[-1]
        write(tag, dict(info, state="fail", warning=f"{type(e).__name__}: {e}"[:600], search_seconds=round(time.perf_counter() - t0, 1), where=f"{tb.filename.rsplit(chr(92), 1)[-1]}:{tb.lineno} {tb.name}"))
