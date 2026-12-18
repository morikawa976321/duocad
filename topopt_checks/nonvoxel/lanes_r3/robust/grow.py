"""表面の成長(relight/r3/cao/cao3.py)→ 修理(relight/r3/repair.py --mode thicken --shrink)を、新しい題材で回す。
担当のファイルは書き換えず、実行時に題材表と除外の判定だけを差し替える。lanes/relight の .venv で、wrap.py grow から呼ぶ。

    <relight の python> wrap.py grow <case> <出力.npz> <出発形.npz>

出発形は今の方式の完成形(out/peel_<case>_s0.npz)。引数は 3題材(dilution120 / dilution300 / path600)で合格したときと同じ
(--iters 30 --sf-goal 2.12。cao3 の他の既定のまま)。形が出たら out/<tag>.npz と out/<tag>.json(state=done)、
出なかった・例外で止まったら理由を out/<tag>.json(state=fail)に残す。途中の形・ログは work/<tag>/。
"""
import json, shutil, sys, time, traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; OUT = HERE / "out"; WORK = HERE / "work"
RELIGHT = LAB / "lanes" / "relight"; R3 = RELIGHT / "r3"
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(R3 / "cao"))
import cases4                                  # noqa: E402
import cao3                                    # noqa: E402  (relight の ROOT などを sys.path へ足す)
sys.path.insert(0, str(R3))
import repair                                  # noqa: E402  (lib を sys.path へ足し、lib/core.py を読む)
import solidmask                               # noqa: E402

ITERS, SF_GOAL = 30, 2.12
NEW_MODELS = {v["model"] for v in cases4.NEW.values()}
STATE = {}
_load_problem, _physical_exclusion = cao3.load_problem, cao3.physical_exclusion


def _load(*a, **k):
    STATE["prob"] = _load_problem(*a, **k)
    return STATE["prob"]


def _exclusion(model, X, Y, Z, wall_gap=0.0):
    """新しい題材の置けない所 = モデルの除外ソリッドの中にセル中心があるセル(膨らませない。手書きの除外も膨らませていない)。
    既存の題材(topopt_idle_*)は元の手書きのまま。"""
    if model not in NEW_MODELS:
        return _physical_exclusion(model, X, Y, Z, wall_gap)
    m = solidmask.inside(STATE["prob"].exclude_shapes, X, Y, Z)
    STATE["excluded_cells"] = int(m.sum())
    return m


def register():
    cao3.load_problem, cao3.physical_exclusion = _load, _exclusion
    for k, v in cases4.NEW.items():
        cao3.CASES[k] = (v["model"], v["kw"]); repair.core.CASES[k] = (v["model"], v["kw"])


def ensure_model(case):
    """題材のモデルを relight の models/ へ(無ければ)写す。"""
    m = cases4.NEW[case]["model"]; dst = RELIGHT / "models" / m
    if not dst.exists() or dst.read_bytes() != (HERE / "models" / m).read_bytes():   # 題材を作り直したときは写し直す
        tmp = dst.with_suffix(f".{__import__('os').getpid()}.tmp"); shutil.copy2(HERE / "models" / m, tmp); tmp.replace(dst)


def write(tag, d):
    (OUT / f"{tag}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def main(case, npz, start):
    npz, start = Path(npz), Path(start); tag = npz.stem; OUT.mkdir(exist_ok=True); wd = WORK / tag; wd.mkdir(parents=True, exist_ok=True)
    info = dict(case=case, tag=tag, method="grow", start=start.name, iters=ITERS, sf_goal=SF_GOAL)
    t0 = time.perf_counter()
    if not start.exists():   # 方式の結果ではない(出発形はこれから出来るかもしれない)ので、json は残さない
        print(f"出発形が無い: {start}", flush=True); return
    try:
        if case not in cases4.NEW: raise KeyError(f"題材 {case} が cases4.NEW に無い")
        ensure_model(case); register()
        for p in (wd / f"{case}.npz", wd / "repaired.npz", wd / "repaired.json"): p.unlink(missing_ok=True)
        best = cao3.run(case, ITERS, 0.3, 0.5, SF_GOAL, wd, start=str(start), log=lambda s: print(s, flush=True))
        t1 = time.perf_counter(); hist = json.loads((wd / f"{case}.log.json").read_text(encoding="utf-8"))["history"]
        info.update(grow_seconds=round(t1 - t0, 1), excluded_cells=STATE.get("excluded_cells"),
                    grow_best=None if best is None else dict(volume=best[0], sf=best[1], it=best[4]),
                    grow_last=hist[-1] if hist else None, grow_max_sf=max((h["sf"] for h in hist if h.get("sf") is not None), default=None))
        if best is None:
            raise RuntimeError(f"成長が安全率 {SF_GOAL * 0.985:.3f} 以上の形(メッシュ検査も通る)を一度も出さなかった(最大 {info['grow_max_sf']})")
        sys.argv = ["repair.py", case, str(wd / f"{case}.npz"), str(wd / "repaired.npz"), "--mode", "thicken", "--shrink"]
        repair.main()
        rep = json.loads((wd / "repaired.json").read_text(encoding="utf-8")) if (wd / "repaired.json").exists() else {}
        info.update(repair=rep, search_seconds=round(time.perf_counter() - t0, 1))
        if not (wd / "repaired.npz").exists():
            raise RuntimeError(f"修理が、安全率と最小幅を満たす形を見つけなかった({rep.get('result')}、幅不足点 {rep.get('thin_after_repair')})")
        shutil.copy2(wd / "repaired.npz", npz); write(tag, dict(info, state="done"))
        print("grow done", tag, info.get("repair"), flush=True)
    except Exception as e:   # 方式が途中で例外を出して止まったのは、その方式の結果として残す
        traceback.print_exc()
        write(tag, dict(info, state="fail", warning=f"{type(e).__name__}: {e}"[:600], search_seconds=round(time.perf_counter() - t0, 1),
                        where=traceback.extract_tb(e.__traceback__)[-1].name + f":{traceback.extract_tb(e.__traceback__)[-1].lineno}"))
