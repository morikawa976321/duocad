"""1・2・3の結果を1つの json にまとめ、表を出す。"""
import json, sys
from pathlib import Path
import numpy as np
H = Path(__file__).resolve().parent; LAB = H.parents[1]; O = H / "out"; rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))
def one(tag):
    if not (O / f"{tag}.score2.json").exists(): return dict(tag=tag, ok=False, why=["未"] if not (O / f"{tag}.json").exists() and not (O / f"{tag}.npz").exists() else ["採点前"] if (O / f"{tag}.npz").exists() else ["形なし"], info=rd(O / f"{tag}.json") if (O / f"{tag}.json").exists() else None)
    s = rd(O / f"{tag}.score2.json"); t = rd(O / f"{tag}.tilt.json").get("factor3", {}) if (O / f"{tag}.tilt.json").exists() else {}; i = rd(O / f"{tag}.json") if (O / f"{tag}.json").exists() else {}
    return dict(tag=tag, ok=s["valid"], why=s["reasons"], vol=s.get("volume_mm3"), sf=s.get("safety_factor"), sf05=s.get("safety_factor_fine"), t15=s.get("sf_tilt15_worst"), t15f=(t.get("cone") or {}).get("15"), w=s.get("min_width_mm"), req=s.get("min_width_requested_mm"), width=i.get("width"), sec=i.get("search_seconds"), ev=i.get("evaluations"), raw=i.get("material_mm3"))
num = rd(LAB / "viz/data/num.json"); out = dict(plus=[], new=[], collapse=[])
for l in (H / "q_plus.txt").read_text(encoding="utf-8").splitlines() + ["plus path600 plus_path600_s0 0 0 0"]:
    m, c, tag, *sh = l.split(); t = tag.rsplit("_", 1)[1]; b = next((r for r in num["runs"] if r["m"] == "peel" and r["case"] == c and r["seed"] == ("0" if t == "s0" else t)), None)
    out["plus"].append(dict(case=c, seed=t, base=b, **one(tag)))
for l in (H / "q_new.txt").read_text(encoding="utf-8").splitlines():
    m, c, tag, *sh = l.split(); out["new"].append(dict(m=m, case=c, seed=tag.rsplit("_", 1)[1], **one(tag)))
for p in sorted((H / "collapse").glob("*.json")): out["collapse"].append(dict(name=p.stem, **{k: v for k, v in rd(p).items()}))
(H / "all4.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
f = lambda x, n=2: "-" if x is None else f"{x:.{n}f}"
if __name__ == "__main__":
    for r in sorted(out["plus"], key=lambda r: (r["case"], r["seed"])):
        if r["why"] != ["未"]: print(r["case"], r["seed"], "合格" if r["ok"] else r["why"], f(r.get("vol"), 0), "今", f(r["base"] and r["base"]["vol"], 0), "SF", f(r.get("sf")), f(r.get("sf05")), "幅", f(r.get("w")), "15°", f(r.get("t15f")), "採点15°", f(r.get("t15")), "今", f(r["base"] and r["base"]["t15"]), "秒", r.get("sec"), "球前→後", [(round(x["volume"]), x["thin_strict"]) for x in r.get("width") or []])
    for c in ("dilution120", "dilution300", "path600"):
        g = [r for r in out["plus"] if r["case"] == c and r.get("vol")]
        if g: print(c, "合格", sum(r["ok"] for r in g), "/", len(g), "平均", round(np.mean([r["vol"] for r in g])), "今の平均", round(np.mean([r["base"]["vol"] for r in g if r["base"]])))
    for r in out["new"]:
        if r["why"] != ["未"]: print(r["tag"].ljust(18), "合格" if r["ok"] else r["why"], f(r.get("vol"), 0), "SF", f(r.get("sf")), f(r.get("sf05")), "幅", f(r.get("w")), "15°", f(r.get("t15f")), (r.get("info") or {}).get("state", ""), (r.get("info") or {}).get("warning", ""))
    for r in out["collapse"]: print(r["name"].ljust(24), "つぶれ", f(r["collapse"]), "倍 平ら", r["flat"], f"{r['load_N']:g} N", "たわみ係数", f(r["compliance"], 1), r["seconds"], "秒")
