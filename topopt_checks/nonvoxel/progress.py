"""走っている担当の様子を1画面で出す。費用はログのトークン数からの概算。"""
import json, subprocess, time
from pathlib import Path
LAB = Path(__file__).resolve().parent
status = json.loads((LAB / "logs/status.json").read_text(encoding="utf-8"))
print("now", time.strftime("%m-%d %H:%M"))
for lane, log in (("levelset", "levelset.r2.resume"), ("bodyfit", "bodyfit.r2"), ("groundstructure", "groundstructure.r2.resume")):
    st = status.get(f"{lane}.r2", {})
    use, text, result = {}, "", None
    for line in (LAB / f"logs/{log}.jsonl").read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("type") == "result":
            result = d
        if d.get("type") != "assistant" or d.get("parent_tool_use_id"):
            pass
        if d.get("type") == "assistant":
            m = d["message"]
            u = m.get("usage") or {}
            old = use.get(m.get("id"), {})
            use[m.get("id")] = {k: max(u.get(k) or 0, old.get(k, 0)) for k in
                                ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
            for c in m.get("content", []):
                if c.get("type") == "text" and c["text"].strip():
                    text = c["text"].strip()
    tot = {k: sum(u[k] for u in use.values()) for k in next(iter(use.values()))} if use else {}
    cost = (tot.get("input_tokens", 0) * 4 + tot.get("output_tokens", 0) * 20 + tot.get("cache_read_input_tokens", 0) * 0.2
            + tot.get("cache_creation_input_tokens", 0) * 5) / 1e6
    d = LAB / "lanes" / lane
    subs = sorted(p.name for p in (d / "submissions2").glob("*.npz")) if (d / "submissions2").exists() else []
    commits = subprocess.run(["git", "-C", str(d), "log", "--since=2026-12-14 12:00", "--format=%h %ad %s", "--date=format:%H:%M", "-6"],
                             capture_output=True, text=True, encoding="utf-8").stdout.strip()
    rep = d / "REPORT2.md"
    print(f"\n== {lane}: {st.get('state')} start={st.get('started')} cap={st.get('budget')} est=${cost:.2f} msgs={len(use)}"
          + (f" cli_cost={result.get('total_cost_usd')} {result.get('subtype')}" if result else ""))
    print("submissions2:", subs, "| REPORT2.md:", f"{rep.stat().st_size}B {time.strftime('%H:%M', time.localtime(rep.stat().st_mtime))}" if rep.exists() else "none")
    print("commits:", commits or "(none)")
    print("last:", text[-500:])
