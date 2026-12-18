"""設計の寸法を乱択の山登りで詰める(designer の search.py の改造)。幅不足(thin_points>0)と安全率不足を罰則にする。
<python> search2.py <plan.json>
plan: [{"tag","case","module","func","fixed":{...},"var":{"名前":[初期,下限,上限,歩幅],...},"iters":N,"factor":3,"target":2.06,"seed":0}]
名前は "pb0.1" のように添字つきも可。結果: out/<tag>_best.npz と out/<tag>_best.json、ログは out/search_<tag>.log"""
from __future__ import annotations
import importlib, json, sys, time
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import evaluate as ev, geom as g  # noqa: E402

OUT = HERE.parent / "out"
OUT.mkdir(exist_ok=True)


def assemble(fixed, names, x):
    kw = json.loads(json.dumps(fixed))
    for n, v in zip(names, x):
        if "." in n:
            base, i = n.split(".")
            kw[base][int(i)] = float(v)
        else:
            kw[n] = float(v)
    return kw


def objective(r, target):
    if r is None or r["failed"] or r["outside"] or r["conditions"] != "pass":
        return 1e9
    short = max(0.0, target - r["sf"])
    pen = 1.0 + 4.0 * short
    if r.get("thin_points", 0) > 0:
        pen *= 1.5
    return r["volume"] * pen


def run_one(spec, case):
    tag = spec["tag"]
    fixed, var = spec.get("fixed", {}), spec["var"]
    names = list(var)
    x = np.array([var[n][0] for n in names], float)
    if spec.get("init_from"):  # 前段の最良の寸法から始める
        prev = json.loads((OUT / f"{spec['init_from']}_best.json").read_text(encoding="utf-8"))["kw"]
        for i, n in enumerate(names):
            x[i] = prev[n.split(".")[0]][int(n.split(".")[1])] if "." in n else prev[n]
    lo = np.array([var[n][1] for n in names], float)
    hi = np.array([var[n][2] for n in names], float)
    step = np.array([var[n][3] for n in names], float)
    fn = getattr(importlib.import_module(spec["module"]), spec["func"])
    target, factor = spec.get("target", 2.06), spec.get("factor", 3)
    log = (OUT / f"search_{tag}.log").open("a", encoding="utf-8")
    rng = np.random.default_rng(spec.get("seed", 0))

    def run(xv):
        kw = assemble(fixed, names, xv)
        try:
            solid = fn(**kw)
            v, f = g.to_arrays(solid)
            r = case.analyze(v, f, factor=factor, width=True)
        except Exception as e:  # noqa: BLE001
            log.write(f"ERR {json.dumps(kw)} {str(e)[:100]}\n")
            return kw, None, None
        return kw, r, (v, f)

    kw, r, vf = run(x)
    best = (objective(r, target), x.copy(), kw, r, vf)
    log.write(f"start J={best[0]:.0f} {json.dumps(kw)} {ev.fmt(r) if r else ''}\n"); log.flush()
    fails, t0 = 0, time.time()
    for it in range(int(spec["iters"])):
        y = best[1].copy()
        k = rng.choice(len(names), size=min(len(names), int(rng.integers(1, 3))), replace=False)
        y[k] += rng.normal(0, 1, len(k)) * step[k]
        y = np.clip(y, lo, hi)
        kw, r, vf = run(y)
        J = objective(r, target)
        if J < best[0]:
            best = (J, y, kw, r, vf)
            fails = 0
            log.write(f"{it} BEST J={J:.0f} {json.dumps(kw)} {ev.fmt(r)}\n")
            print(tag, it, "BEST", round(J), "vol", round(r["volume"]), "sf", round(r["sf"], 3), "thin", r.get("thin_points"), flush=True)
        else:
            fails += 1
            if fails >= 6:
                step = step * 0.7
                fails = 0
            log.write(f"{it} J={J:.0f} sf={r['sf'] if r else None}\n")
        log.flush()
    J, _, kw, r, vf = best
    (OUT / f"{tag}_best.json").write_text(json.dumps(dict(kw=kw, J=J, result={k: v for k, v in (r or {}).items() if k != "hot"}), default=float, indent=1), encoding="utf-8")
    if vf is not None:
        np.savez(OUT / f"{tag}_best.npz", vertices=vf[0], faces=vf[1])
    log.write(f"DONE {time.time() - t0:.0f}s {json.dumps(kw)}\n"); log.close()
    print(tag, "DONE", json.dumps(kw), "vol", r and round(r["volume"]), "sf", r and round(r["sf"], 3), flush=True)


def main():
    plans = [Path(sys.argv[1])]
    nxt = plans[0].with_name(plans[0].stem + "2.json")  # plan_SX.json の次段は plan_SX2.json があれば続けて回す
    if nxt.exists():
        plans.append(nxt)
    cases = {}
    for pl in plans:
        for spec in json.loads(pl.read_text(encoding="utf-8")):
            if spec["case"] not in cases:
                cases[spec["case"]] = ev.Case(spec["case"])
            run_one(spec, cases[spec["case"]])
    for c in cases.values():
        c.close()


if __name__ == "__main__":
    main()
