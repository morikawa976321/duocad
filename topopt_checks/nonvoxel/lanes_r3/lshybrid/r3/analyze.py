"""lshybrid r3 の集計: r3/out/<case>__<cfg>.json(と .score2.json)から、K 通りの最良・粗い段の指標の相関・時間の曲線を出す。

測る前に決めた指標と合否の線(結果を見てから変えたら、変えたことを報告に書く。この文面は結果の前にコミットした):

- 合格 = ref/score2.py の valid(0.667 mm と 0.5 mm の安全率がどちらも 2.0 以上、最小幅 pass、置けない所 0)。
  仕上げの中の自己判定(Finisher.judged)は参考。score2 を測っていない候補は、自己判定の体積を「自己判定」と明記して使う。
- K 通りの最良: 全条件で同じ設定の組から K 個を選び、合格のうち最軽量を採る。期待値は K 個の全組み合わせの平均
  (全部不合格の組み合わせは不合格として数え、合格率も出す)。時間は 1 本の壁時計の平均 × K(順に解く)。
- 粗い段の指標: (a) 1 mm 段で拾った形の体積、(b) 同・安全率で補正した体積(体積 × max(1, 2.2/安全率))、
  (c) 0.667 mm の最初の 1 回の評価(オフセット 0)の体積と安全率から作る補正体積(体積 × max(1, 2.02/安全率))。
  仕上げ後の体積との Spearman 順位相関を条件ごとに出す。「粗い段で見分けられる」= ρ ≥ 0.7 かつ 仕上げ後の最良が粗い順位の上位 2 に入る。
- 同じ合計時間で今の方式と比べる。今の方式(除外つき、1 本ずつ・3 コア): dilution120 165 秒 / dilution300 583 秒 / path600 48 秒、
  体積 15,091 / 19,524 / 10,403 mm³。レベルセットの時間は他の担当と PC を共有する負荷の壁時計。同じ設定の単独実行(REPORT2: 122 / 169 / 116 秒)との比を
  負荷倍率として併記する。
- 今の方式 → レベルセット仕上げ: 成功 = score2 が valid で、今の方式の完成形より体積が 5% 以上小さい(今の方式の完成形は最小幅で score2 に落ちる
  ので、valid になること自体も成果として分けて書く)。
- 核生成: 同じ条件の設定違い(H0〜H6)の体積の平均より 5% 以上小さく、dilution120 と path600 の両方でそうなら「効く」。
- hanger90: score2 の安全率 2.0 以上、最小幅は保持体由来を除いた判定で pass なら「通る」。
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent / "out"
BASE = {"dilution120": (15091, 165), "dilution300": (19524, 583), "path600": (10403, 48)}  # 体積、探索秒
SOLO = {"dilution120": 122, "dilution300": 169, "path600": 116}  # round 2 の単独 3 コアの所要秒


def load(case: str, cfgs: list[str] | None = None) -> dict:
    rows = {}
    for p in sorted(OUT.glob(f"{case}__*.json")):
        name = p.stem.split("__", 1)[1]
        if name.endswith(".score2") or name.endswith(".coarse") or ".peel" in name:
            continue
        if cfgs and name not in cfgs:
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        if "t_finish" not in d:
            continue
        s2p = OUT / f"{case}__{name}.score2.json"
        d["score2"] = json.loads(s2p.read_text(encoding="utf-8")) if s2p.exists() else None
        rows[name] = d
    return rows


def final_volume(d: dict) -> float | None:
    """score2 があればその体積(合格のときだけ)、なければ自己判定の体積。不合格は None。"""
    s = d.get("score2")
    if s is not None:
        return float(s["volume_mm3"]) if s.get("valid") else None
    return float(d["result"][1]) if d.get("passed") and d.get("result") else None


def coarse_proxies(d: dict) -> dict:
    st = d.get("stage2") or {}
    out = {}
    if st.get("pick_vol"):
        out["a_vol1mm"] = st["pick_vol"]
        out["b_vol1mm_sf"] = st["pick_vol"] * max(1.0, 2.2 / st["pick_sf"])
    first = next((e for e in d.get("evals", []) if e[0] == "off=+0.000"), None)
    if first and first[1]:
        out["c_first3"] = first[2] * max(1.0, 2.02 / first[1])
    return out


def spearman(x, y) -> float:
    rx = np.argsort(np.argsort(x)).astype(float)
    ry = np.argsort(np.argsort(y)).astype(float)
    if rx.std() == 0 or ry.std() == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])


def best_of_k(vols: dict[str, float | None], times: dict[str, float], ks=(1, 2, 4, 8)) -> list[dict]:
    names = list(vols)
    res = []
    for k in ks:
        if k > len(names):
            continue
        mins, passes = [], 0
        combos = list(itertools.combinations(names, k))
        for c in combos:
            v = [vols[n] for n in c if vols[n] is not None]
            if v:
                mins.append(min(v))
                passes += 1
        res.append(dict(K=k, pass_rate=passes / len(combos), exp_best=float(np.mean(mins)) if mins else None,
                        worst=float(np.max(mins)) if mins else None, time=k * float(np.mean([times[n] for n in names]))))
    return res


GROUPS = {
    # 木から出発する(追加の入力なし)設定の集まり。K 通りの最良はこの中から選ぶ
    "hull": ["H0", "H1", "H2", "H3", "H4", "H5", "H6", "P0", "P1", "X1"],
    # 既存の形(今の方式・1 回目のレベルセット・四面体の密度法)から出発する設定も足したもの
    "all": ["H0", "H1", "H2", "H3", "H4", "H5", "H6", "P0", "P1", "X1", "B0", "L0", "T0"],
}


def first_eval_seconds(case: str, cfg: str) -> float | None:
    """仕上げの最初の 1 回(オフセット 0)の評価が終わるまでの秒(ログの最後の finish 区間)。"""
    p = OUT / f"{case}__{cfg}.log"
    if not p.exists():
        return None
    t = None
    for line in p.read_text(encoding="utf-8").splitlines():
        if "stage=finish" in line:
            t = None
        elif t is None and "off=+0.000 vol=" in line:
            try:
                t = float(line.split("s]")[0].strip("[ "))
            except ValueError:
                pass
    return t


def screen(rows, vols, proxy, k, m, extra=None):
    """K 個を粗い段まで解き、proxy の小さい上位 M 個だけ仕上げる。全 K 個の組み合わせでの期待最良・合格率・時間。"""
    names = [n for n in rows if proxy(rows[n]) is not None]
    res, passes, ts = [], 0, []
    combos = list(itertools.combinations(names, k))
    for c in combos:
        top = sorted(c, key=lambda n: proxy(rows[n]))[:m]
        v = [vols[n] for n in top if vols[n] is not None]
        t = sum(rows[n]["t_coarse"] for n in c) + sum(rows[n]["t_finish"] for n in top)
        if extra:
            t += sum(extra(rows[n]) for n in c)
        ts.append(t)
        if v:
            res.append(min(v))
            passes += 1
    return dict(K=k, M=m, pass_rate=passes / max(1, len(combos)), exp_best=float(np.mean(res)) if res else None,
                time=float(np.mean(ts)) if ts else None)


def main() -> None:
    cases = sys.argv[1:] or ["dilution120", "dilution300", "path600"]
    for case in cases:
        rows = load(case)
        if not rows:
            continue
        print(f"== {case}  ({len(rows)} 設定)")
        vols = {n: final_volume(d) for n, d in rows.items()}
        times = {n: d["t_total"] for n, d in rows.items()}
        for n, d in rows.items():
            pr = coarse_proxies(d)
            v = vols[n]
            print(f"  {n:4s} 合格={'Y' if v else 'n'} 体積={v and round(v)} 自己判定={d['result'] and round(d['result'][1])} "
                  f"粗{d['t_coarse']:.0f}s 仕上{d['t_finish']:.0f}s " + " ".join(f"{k}={v2:.0f}" for k, v2 in pr.items()))
        ok = [n for n in rows if vols[n]]
        for key in ("a_vol1mm", "b_vol1mm_sf", "c_first3"):
            xs = [(coarse_proxies(rows[n]).get(key), vols[n]) for n in ok if coarse_proxies(rows[n]).get(key)]
            if len(xs) >= 4:
                rho = spearman([a for a, _ in xs], [b for _, b in xs])
                order = sorted(ok, key=lambda n: coarse_proxies(rows[n]).get(key, 1e18))
                best = min(ok, key=lambda n: vols[n])
                print(f"  相関 {key}: rho={rho:.2f} (n={len(xs)}) 仕上げ後の最良 {best} の粗い順位 {order.index(best) + 1}")
        for r in best_of_k(vols, times):
            b = BASE.get(case)
            print(f"  K={r['K']}: 合格率 {r['pass_rate']:.2f} 期待最良 {r['exp_best'] and round(r['exp_best'])} "
                  f"最悪 {r['worst'] and round(r['worst'])} 時間 {r['time']:.0f}s (今の方式 {b})")


if __name__ == "__main__":
    main()
