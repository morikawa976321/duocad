"""duocad の題材を、MitCad に渡す STEP(設計空間と保持を別々の立体)と条件の json に書き出す。
    python export_case.py <題材> <出力フォルダ>
設計空間は duocad の定義そのまま(条件の外接箱の凸包から margin 以内。角は球と円柱)から、除外と保持を引き、条件に接する塊だけを残したもの。"""
import json, sys
from pathlib import Path
import numpy as np
LAB = Path(__import__("os").environ["DUOCAD_LAB"]); FIN = LAB / "lanes/final"; sys.path.insert(0, str(FIN)); import cases4, fixmem  # noqa
sys.path.insert(0, str(LAB / "ref")); import score  # noqa
from duocad.topopt import design_space as ds, material  # noqa
from bench_common import orthogonal_axes  # noqa
from OCP.gp import gp_Pnt
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid
from OCP.BRepLib import BRepLib
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.BRepOffset import BRepOffset_Mode
from OCP.GeomAbs import GeomAbs_JoinType
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_ShapeEnum as SE
from OCP.TopoDS import TopoDS
from OCP.STEPControl import STEPControl_Writer, STEPControl_StepModelType
from OCP.Interface import Interface_Static

raw = lambda s: getattr(s, "wrapped", s)
def subs(s, kind):
    e = TopExp_Explorer(s, kind); out = []
    while e.More(): out.append(e.Current()); e.Next()
    return out
def vol(s): g = GProp_GProps(); BRepGProp.VolumeProperties_s(s, g); return g.Mass()
def write(s, path):
    Interface_Static.SetCVal_s("write.step.unit", "MM"); w = STEPControl_Writer(); w.Transfer(s, STEPControl_StepModelType.STEPControl_AsIs); w.Write(str(path))

def offset_hull(corners, margin):
    _, tris, _ = ds.convex_hull(corners); cen = corners.mean(0); sew = BRepBuilderAPI_Sewing(1e-6)
    for a, b, c in tris:
        if np.dot(np.cross(b - a, c - a), (a + b + c) / 3 - cen) < 0: b, c = c, b
        p = BRepBuilderAPI_MakePolygon(*[gp_Pnt(*map(float, x)) for x in (a, b, c)], True); sew.Add(BRepBuilderAPI_MakeFace(p.Wire()).Face())
    sew.Perform(); so = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(subs(sew.SewedShape(), SE.TopAbs_SHELL)[0])).Solid(); BRepLib.OrientClosedSolid_s(so)
    u = ShapeUpgrade_UnifySameDomain(so, True, True, False); u.Build(); m = BRepOffsetAPI_MakeOffsetShape()
    m.PerformByJoin(u.Shape(), float(margin), 1e-4, BRepOffset_Mode.BRepOffset_Skin, False, False, GeomAbs_JoinType.GeomAbs_Arc)
    s = subs(m.Shape(), SE.TopAbs_SOLID)
    if s: return s[0]
    so = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(subs(m.Shape(), SE.TopAbs_SHELL)[0])).Solid(); BRepLib.OrientClosedSolid_s(so); return so

case, out = sys.argv[1], Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
for k, v in cases4.NEW.items(): score.CASES[k] = (v["model"], v["kw"])
p = score.load_case(case); c, sp = p.prepared.conditions, p.prepared.space
hull = offset_hull(np.asarray(sp.corners, float), sp.margin); want = ds.offset_hull_volume(np.asarray(sp.corners, float), sp.margin); body = hull
for t in [raw(s) for s in p.exclude_shapes] + [raw(s) for s in p.keep_shapes]:
    op = BRepAlgoAPI_Cut(body, t); body = op.Shape()
sol = subs(body, SE.TopAbs_SOLID); keeps = [raw(s) for s in p.keep_shapes]
touch = [s for s in sol if any(BRepExtrema_DistShapeShape(s, k).Value() < 1e-3 for k in keeps)]
O = p.doc.optimize; f = np.asarray(c.forces, float); assert len(O.loads) == len(f) and len({tuple(x / np.linalg.norm(x)) for x in f}) == 1
dirs = []
for i, x in enumerate(f):
    e1, e2 = orthogonal_axes(x); dirs.append([e1.tolist(), e2.tolist()])
names = {}
for i, s in enumerate(touch): write(s, out / f"space{i}.step"); names[f"space{i}"] = dict(volume=vol(s), valid=BRepCheck_Analyzer(s).IsValid(), role="design")
for i, s in enumerate(keeps): write(s, out / f"keep{i}.step"); names[f"keep{i}"] = dict(volume=vol(s), valid=BRepCheck_Analyzer(s).IsValid(), role="keep")
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound
B = BRep_Builder(); C = TopoDS_Compound(); B.MakeCompound(C)
for x in touch + keeps: B.Add(C, x)
write(C, out / "all.step")
grid_v = sp.element_count * sp.grid.spacing**3
d = dict(case=case, bodies=names, hull_volume=vol(hull), hull_volume_formula=want, solids=[vol(s) for s in sol], grid_volume=grid_v, spacing=sp.grid.spacing, forces=f.tolist(), tilt_axes=dirs,
         loads=O.loads, fixtures=O.fixtures, young=material.DEFAULT_YOUNGS_MODULUS_MPA, poisson=material.POISSON_RATIO, allowable=material.DEFAULT_ALLOWABLE_MPA, min_width=float(p.resolved.min_width.requested_mm), target=2.0)
(out / "case.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
print(case, "凸包", round(vol(hull)), "式", round(want), "| 立体", [round(vol(s)) for s in sol], "→ 使う", [round(vol(s)) for s in touch], "| 保持", [round(vol(s)) for s in keeps], "| 格子の体積(保持込み)", round(grid_v), "| 妥当", all(x["valid"] for x in names.values()), "荷重", f.tolist())
