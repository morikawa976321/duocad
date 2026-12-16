"""規則の名前 → auto_keepout.Rules(eval_zones.py と run_e2e.py が共有)。"""
from duocad.topopt import auto_keepout as ak


def parse_rules(name: str) -> ak.Rules:
    base, *extra = name.split("+")
    kw = dict(S0=dict(fixed_hole="hole"), S1=dict(seat_ratio=1.67), S2=dict(seat_ratio=2.0))[base]
    for e in extra:
        if e == "L4":
            kw.update(load_plane="prism", load_depth_mm=4.0)
        elif e == "LI":
            kw.update(load_plane="prism", load_depth_mm=None)
        elif e == "NL":
            kw.update(load_hole="off")
        elif e == "W":
            kw.update(infer_wall=True)
        elif e == "KH":
            kw.update(keep_holes=True)
        else:
            raise SystemExit("unknown " + e)
    return ak.Rules(**kw)
