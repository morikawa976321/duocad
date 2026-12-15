"""results/ の四面体の値とボクセル採点の値を表にする。  python -m bodyfit.table"""
import json
from pathlib import Path

LAB = Path(__import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
HERE = Path(__file__).resolve().parent.parent


def vox(tag, case):
    out = {}
    for sp in ("667", "500"):
        p = LAB / "ref" / "rescored" / f"{tag}_{case}_{sp}.json"
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            out[sp] = d.get("safety_factor")
            out.setdefault("valid", d.get("valid"))
            out.setdefault("reasons", d.get("reasons"))
            out.setdefault("volume", d.get("volume_mm3"))
    p = HERE / "results" / f"vox_{tag}_{case}.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        out["667"], out["500"] = d.get("safety_factor"), d.get("safety_factor_fine")
        out["valid"], out["reasons"], out["volume"] = d.get("valid"), d.get("reasons"), d.get("volume_mm3")
    return out


def rows():
    for p in sorted((HERE / "results").glob("*.json")):
        if p.name.startswith("vox_"):
            continue
        tag, case = p.stem.rsplit("_", 1)
        d = json.loads(p.read_text(encoding="utf-8"))
        lv = [x for x in d["levels"] if "sf" in x]
        yield dict(tag=tag, case=case, tet=d, levels=lv, vox=vox(tag, case))


def fmt(x, n=2):
    return "-" if x is None else f"{x:.{n}f}"


def summary(r):
    v, lv = r["vox"], r["levels"]
    hs = [x.get("sigma4_hotspot_mpa") for x in lv if x.get("sigma4_hotspot_mpa")]
    last = lv[-1] if lv else {}
    return dict(case=r["case"], tag=r["tag"], volume=v.get("volume"), vox667=v.get("667"), vox500=v.get("500"),
                vox_valid=v.get("valid"), vox_reasons=v.get("reasons"),
                tet_sf=[(x["spacing"], x["sf"]) for x in lv],
                tet_hs_sf=[(x["spacing"], 40.0 / x["sigma4_hotspot_mpa"]) for x in lv if x.get("sigma4_hotspot_mpa")],
                hs_change=(hs[-1] / hs[-2] - 1) if len(hs) >= 2 else None,
                junction=last.get("top4_junction_share"))


if __name__ == "__main__":
    print("| 題材 | 提出 | 体積 mm³ | ボクセル SF 0.667 / 0.5 | 四面体 表面 SF(網目 3.0/1.0/0.5) | 四面体 外挿 SF(同) | 外挿の最後の変化 | 入隅の割合 |")
    print("|---|---|---|---|---|---|---|---|")
    for r in sorted(rows(), key=lambda r: (r["case"], r["tag"])):
        m = summary(r)
        sfs = " / ".join(f"{fmt(x)}" for _, x in m["tet_sf"])
        hss = " / ".join(fmt(x) for _, x in m["tet_hs_sf"])
        ch = m["hs_change"]
        print(f"| {m['case']} | {m['tag']} | {fmt(m['volume'], 0)} | {fmt(m['vox667'])} / {fmt(m['vox500'])} | {sfs} | {hss} | "
              f"{'-' if ch is None else f'{100 * ch:+.1f}%'} | {fmt(m['junction'])} |")
