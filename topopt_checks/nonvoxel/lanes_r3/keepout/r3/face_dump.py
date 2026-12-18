import sys, math
sys.path.insert(0, ".")
sys.path.insert(0, "r3")
from inspect_models import open_doc
from duocad import brep_topology as bt, brep_geometry as bg
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopoDS import TopoDS
from OCP.GeomAbs import GeomAbs_SurfaceType as T
doc, temp = open_doc(sys.argv[1])
ids = sys.argv[2:]
for b in doc.bodies:
    if ids and b.id not in ids: continue
    print("==", b.id, b.name)
    for i in range(1, bt.face_count(b.shape)+1):
        f = bt.face_of(b.shape, i)
        a = BRepAdaptor_Surface(TopoDS.Face_s(f))
        t = a.GetType()
        s = f"{i} {bg.classify_face(f)} area={bg._face_props(f)[0]:.2f} c={[round(v,2) for v in bg._face_props(f)[1]]} n={[round(v,3) for v in bg._face_normal(f)]}"
        if t == T.GeomAbs_Cylinder:
            c = a.Cylinder(); p = c.Position()
            s += f" CYL r={c.Radius():.3f} loc={[round(p.Location().X(),2),round(p.Location().Y(),2),round(p.Location().Z(),2)]} dir={[round(p.Direction().X(),3),round(p.Direction().Y(),3),round(p.Direction().Z(),3)]} v=[{a.FirstVParameter():.2f},{a.LastVParameter():.2f}] u=[{math.degrees(a.FirstUParameter()):.0f},{math.degrees(a.LastUParameter()):.0f}]"
        if t == T.GeomAbs_Torus:
            c = a.Torus(); p = c.Position()
            s += f" TOR R={c.MajorRadius():.3f} r={c.MinorRadius():.3f} loc={[round(p.Location().X(),2),round(p.Location().Y(),2),round(p.Location().Z(),2)]} dir={[round(p.Direction().X(),3),round(p.Direction().Y(),3),round(p.Direction().Z(),3)]} u=[{math.degrees(a.FirstUParameter()):.0f},{math.degrees(a.LastUParameter()):.0f}] v=[{math.degrees(a.FirstVParameter()):.0f},{math.degrees(a.LastVParameter()):.0f}]"
        print(s)
