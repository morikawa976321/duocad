"""MitCad の Topology Optimization(Target: Lightest)を画面なしで流し、できた形を npz にする。
    python mitcad_run.py <題材フォルダ> <タグ> --member <mm> [--voxel <mm>] [--sf 2.0] [--ring 8] [--cpu]
荷重ケース: 公称 + 15° 傾けた --ring 方向(大きさは同じ)。固定・荷重の面は面積・向き・中心で duocad の面と突き合わせる。"""
import argparse, json, math, subprocess, time
from pathlib import Path
import numpy as np
CLI = Path(__import__("os").environ["MITCAD_CLI"])
a = argparse.ArgumentParser(); a.add_argument("dir", type=Path); a.add_argument("tag"); a.add_argument("--member", type=float); a.add_argument("--voxel", type=float); a.add_argument("--sf", type=float, default=2.0)
a.add_argument("--ring", type=int, default=8); a.add_argument("--cpu", action="store_true"); a.add_argument("--obstacles", action="store_true"); a.add_argument("--iters", type=int); a = a.parse_args()
D = a.dir.resolve(); d = json.loads((D / "case.json").read_text(encoding="utf-8"))
def cli(*x, ok=(0,)):
    r = subprocess.run([str(CLI), *map(str, x)], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=D)
    if r.returncode not in ok: raise SystemExit(f"mitcad-cli {x[0]} 終了 {r.returncode}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    return r.stdout
def queries(design, qs):
    (D / "empty.json").write_text("[]"); arg = []
    for i, q in enumerate(qs): (D / f"_q{i}.json").write_text(json.dumps(q)); arg += ["--query", f"_q{i}.json", f"_a{i}.json"]
    cli("run", "empty.json", "--open", design, *arg); out = [json.loads((D / f"_a{i}.json").read_text(encoding="utf-8")) for i in range(len(qs))]
    for i in range(len(qs)): (D / f"_q{i}.json").unlink(); (D / f"_a{i}.json").unlink()
    return out
base = D / "base.mitcad"
if not base.exists(): cli("import", "all.step", "--structure", "base", "--save", base)
props = queries(base, [{"query": "properties"}])[0]["bodies"]; uid = [b["uid"] for b in props]
cen = {b["uid"]: np.asarray(b.get("center_of_mass") or b.get("center")) for b in props}; volu = {b["uid"]: b["volume"] for b in props}
design = [u for u in uid if any(abs(volu[u] - x["volume"]) < 1e-3 * x["volume"] and x["role"] == "design" for x in d["bodies"].values())]; keep = [u for u in uid if u not in design]
assert len(keep) == sum(x["role"] == "keep" for x in d["bodies"].values()), (volu, d["bodies"])
F = dict(zip(keep, queries(base, [{"query": "faces", "body": u} for u in keep])))
flat = [(u, f["names"][0], f) for u in keep for f in F[u]]; M = queries(base, [{"query": "measure", "a": {"body": u, "face": n}} for u, n, _ in flat]); M = [m["a"] for m in M]
def match(face):
    """duocad の面(面積・中心・平面なら法線) → MitCad の面の名前。中心は、平面では面の重心、円柱では面の中点が軸上に無いので面の外接箱の中心ではなく、同じボディの重心の近さで決める。"""
    c = np.asarray(face["center"], float); cand = []
    for (u, n, f), m in zip(flat, M):
        if abs(f["area"] - face["area"]) > 2e-3 * face["area"]: continue
        pl = m.get("plane")
        if pl:
            nn = np.asarray(pl["normal"], float)
            if np.dot(nn, face["normal"]) < 0.999 or abs(np.dot(c - np.asarray(pl["origin"], float), nn)) > 1e-3: continue
        cand.append((float(np.linalg.norm(cen[u] - c)), u, n, f["surface"]))
    cand.sort(); assert cand and (len(cand) == 1 or cand[1][0] - cand[0][0] > 1.0), (face, cand); return cand[0]
fx = [match(f) for f in d["fixtures"]]; ld = [match(f) for f in d["loads"]]; assert len({x[2] for x in fx + ld}) == len(fx) + len(ld)
f0 = np.asarray(d["forces"], float); loads, cases = [], []
for k in range(-1, a.ring):
    row = []
    for i, x in enumerate(f0):
        m = np.linalg.norm(x); e1, e2 = np.asarray(d["tilt_axes"][i]); t = math.radians(15 if k >= 0 else 0); ph = 2 * math.pi * k / a.ring if k >= 0 else 0
        v = math.cos(t) * x + math.sin(t) * m * (math.cos(ph) * e1 + math.sin(ph) * e2); n = f"L{k + 1}_{i}"; row.append([n, 1]); loads.append({"name": n, "faces": [ld[i][2]], "type": "force", "force": [round(float(y), 9) for y in v]})
    cases.append({"name": f"C{k + 1}", "loads": row})
topo = {"target": "lightest", "min_safety_factor": a.sf, "keep_bodies": keep}
if a.member: topo["filter_radius"] = a.member
if a.voxel: topo["voxel_size"] = a.voxel
if a.iters: topo["max_iterations"] = a.iters
study = {"cmd": "add_simulation_study", "name": "T", "kind": "topology", "bodies": uid, "materials": [{"body": u, "material": "petg"} for u in uid],
         "supports": [{"name": f"S{i}", "faces": [x[2]], "type": "fixed"} for i, x in enumerate(fx)], "loads": loads, "load_cases": cases, "topology": topo}
mat = {"cmd": "create_material", "id": "petg", "name": "PETG derated", "density": 1.27, "class": "plastic", "properties": {"youngs_modulus": d["young"], "poissons_ratio": d["poisson"], "yield_strength": d["allowable"]}}
(D / f"{a.tag}.script.json").write_text(json.dumps([mat, study], indent=1)); des = D / f"{a.tag}.mitcad"
cli("run", f"{a.tag}.script.json", "--open", base, "--save", des, "--force")
chk, st = queries(des, [{"query": "simulation_check", "study": "T"}, {"query": "simulation_studies"}])
print(d["case"], a.tag, "確認", chk, "| 接着", len(st[0].get("contacts", [])), "| 固定", [x[2:] for x in fx], "荷重", [x[2:] for x in ld], flush=True)
if not chk["ready"]: raise SystemExit("設定が足りない")
t0 = time.time(); cache = D / f"{a.tag}.cache"; out = cli("simulate", des, "T", "--cache", cache, *(["--cpu"] if a.cpu else [])); sec = time.time() - t0
(D / f"{a.tag}.result.json").write_text(out, encoding="utf-8")
(D / f"{a.tag}.shape_script.json").write_text(json.dumps([{"cmd": "solve_simulation_study", "name": "T", "cache": str(cache)}])); (D / f"{a.tag}.q.json").write_text(json.dumps({"query": "simulation_topology_shape", "study": "T"}))
cli("run", f"{a.tag}.shape_script.json", "--open", des, "--query", f"{a.tag}.q.json", f"{a.tag}.shape.json"); sh = json.loads((D / f"{a.tag}.shape.json").read_text(encoding="utf-8")); (D / f"{a.tag}.shape.json").unlink()
v = np.asarray(sh["points"], float).reshape(-1, 3); f = np.asarray(sh["triangles"], np.int64).reshape(-1, 3); np.savez(D / f"{a.tag}.npz", vertices=v, faces=f)
r = json.loads(out); T = r.get("topology") or {}; L = T.get("lightest") or {}
(D / f"{a.tag}.run.json").write_text(json.dumps(dict(seconds=round(sec, 1), args={k: str(x) for k, x in vars(a).items()}, volume=sh["volume"], current=sh.get("current")), ensure_ascii=False), encoding="utf-8")
print(f"  {sec:.0f} 秒 体積 {sh['volume']:.0f} 現在の結果か {sh.get('current')} 三角形 {len(f)} | 終わり方", L.get("end"), "保てた", L.get("holds"), "安全率", L.get("safety_factor"), "残す所の中", L.get("kept_safety_factor"), "格子", (T.get("grid") or {}).get("size"), (T.get("grid") or {}).get("cells"), "| 回", [(x.get("iterations"), x.get("mass"), x.get("safety_factor")) for x in L.get("rounds", [])], "|", [m.get("text") for m in L.get("messages", [])], flush=True)
