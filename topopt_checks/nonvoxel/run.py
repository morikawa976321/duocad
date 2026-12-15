"""担当を API キーの課金で並列に走らせる。

    python run.py surface tetdensity ... [--budget 15] [--concurrency 4]
    python run.py --resume surface --budget 10 --message "..."   # 打ち切られた担当の続き
    python run.py levelset groundstructure --round2 --budget 35  # 2回目
    python run.py levelset:40 groundstructure:22 --resume --round2  # 担当ごとの上限。文面は briefs/resume_<lane>.md

status は logs/status.json、各担当の出力は logs/<lane>.jsonl。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

LAB = Path(__file__).resolve().parent
KEY_FILE = Path(os.environ.get("NONVOXEL_KEY_FILE", ""))  # API キー1行だけのファイル。リポジトリの外に置く
CLAUDE = shutil.which("claude") or "claude"
MODEL = "claude-opus-5-5"

LANES = {
    "surface": ("表面を動かす形状最適化",
                "表面に沿った四面体などで応力を解き、応力の高い表面は太らせ、低い表面は削る（生物成長法など）。"
                "穴や枝は作れないので、出発形は自分で選んでよい（今の方式の結果、単純な肉付けなど）。"),
    "levelset": ("適合メッシュのレベルセット法",
                 "境界をレベルセットで持ち、網目を作り直しながら形を変える。穴や枝の切断・結合（トポロジー変化）も扱える。"),
    "tetdensity": ("非構造メッシュ上の密度法",
                   "設計空間を四面体に切り、各四面体の材料の有無・密度を決める（SIMP / BESO の非構造格子版）。"),
    "components": ("部品を置いて動かす",
                   "棒・板などの部品の位置と太さを変数にして最適化する（MMC / geometry projection の考え方）。"),
    "groundstructure": ("骨組みの配置を解いてから肉付け",
                        "多数の候補の棒から残すものを解き（LP など）、3D に肉付けして太さを合わせる。"
                        "過去の試作は付け根の応力と内部の空洞で失敗している（docs の 2 節）。"),
    "cadparam": ("CAD の寸法の最適化",
                 "リブの厚さ、穴の径、輪郭の点などを変数に持つパラメトリックな形を CAD で作り、寸法を最適化する。"),
    "designer": ("Claude が設計者として直し続ける",
                 "あなた自身が設計者として CAD コード（build123d / OCP / manifold3d）で形を書き、"
                 "解析結果（応力の分布）を見て直すことを繰り返す。人間の設計者のやり方。"),
    "neural": ("ニューラルネットの陰関数",
               "形をニューラルネット（陰関数・密度場）で表して最適化する。重すぎる・利点が無いと分かれば、"
               "早めに打ち切って理由を書いてよい。"),
    "bodyfit": ("体に合わせた網目で解析する", "briefs/round2_bodyfit.md を読む。"),
}


def environment() -> dict:
    # このアプリのセッション由来の設定を引き継ぐと、キーでなくアプリのログインや簡易モードで動く
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("CLAUDE", "ANTHROPIC", "MCP_"))}
    env["ANTHROPIC_API_KEY"] = KEY_FILE.read_text(encoding="utf-8-sig").strip()
    env.update(OMP_NUM_THREADS="3", OPENBLAS_NUM_THREADS="3", MKL_NUM_THREADS="3", PYTHONIOENCODING="utf-8")
    return env


def command(budget: float, session: str, *, resume: bool) -> list[str]:
    cmd = [CLAUDE, "-p", "--model", MODEL, "--effort", "xhigh", "--max-budget-usd", f"{budget:g}",
           "--permission-mode", "auto", "--output-format", "stream-json", "--verbose", "--strict-mcp-config"]
    return cmd + (["--resume", session] if resume else ["--session-id", session])


def last_result(log: Path) -> dict:
    found = {}
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if '"type":"result"' in line:
            try:
                found = json.loads(line)
            except json.JSONDecodeError:
                pass
    return {k: found.get(k) for k in ("subtype", "is_error", "total_cost_usd", "num_turns", "result")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("lanes", nargs="+")  # <lane> か <lane>:<上限$>
    ap.add_argument("--budget", type=float, default=15)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--message", default="")
    ap.add_argument("--round2", action="store_true")  # briefs/round2_<lane>.md を新しいセッションで
    args = ap.parse_args()
    budgets = {}
    for spec in args.lanes:
        lane, _, value = spec.partition(":")
        if lane not in LANES:
            ap.error(f"unknown lane: {lane}")
        budgets[lane] = float(value) if value else args.budget

    logs = LAB / "logs"
    status_path = logs / "status.json"
    status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
    common = (LAB / "briefs" / "_common.md").read_text(encoding="utf-8")
    env = environment()
    queue, running, mine = list(budgets), {}, set()

    def save() -> None:
        # 別の run.py が同じファイルへ書くので、自分の担当の行だけを上書きする
        merged = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
        merged.update({k: status[k] for k in mine})
        status_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    while queue or running:
        while queue and len(running) < args.concurrency:
            lane = queue.pop(0)
            title, approach = LANES[lane]
            name = f"{lane}.r2" if args.round2 else lane
            budget = budgets[lane]
            if args.resume:
                session = status[name]["session"]
                prompt = args.message or (LAB / "briefs" / f"resume_{lane}.md").read_text(encoding="utf-8")
            elif args.round2:
                session = str(uuid.uuid4())
                prompt = (LAB / "briefs" / f"round2_{lane}.md").read_text(encoding="utf-8")
            else:
                session = str(uuid.uuid4())
                prompt = common.replace("{title}", title).replace("{approach}", approach) \
                               .replace("{lane}", lane).replace("{budget}", f"{budget:g}")
                (LAB / "briefs" / f"{lane}.md").write_text(prompt, encoding="utf-8")
            log = logs / f"{name}{'.resume' if args.resume else ''}.jsonl"
            out = open(log, "a", encoding="utf-8")
            err = open(logs / f"{name}.err", "a", encoding="utf-8")
            proc = subprocess.Popen(command(budget, session, resume=args.resume), cwd=LAB / "lanes" / lane,
                                    env=env, stdin=subprocess.PIPE, stdout=out, stderr=err, text=True,
                                    encoding="utf-8")
            proc.stdin.write(prompt)
            proc.stdin.close()
            running[name] = (proc, log)
            mine.add(name)
            status[name] = dict(session=session, pid=proc.pid, budget=budget, state="running",
                                started=time.strftime("%Y-%m-%d %H:%M:%S"))
            save()
            print(f"start {lane} pid={proc.pid}", flush=True)
        time.sleep(10)
        for lane, (proc, log) in list(running.items()):
            if proc.poll() is None:
                continue
            del running[lane]
            status[lane].update(state="finished", exit=proc.returncode,
                                finished=time.strftime("%Y-%m-%d %H:%M:%S"), **last_result(log))
            save()
            print(f"done {lane} exit={proc.returncode} cost={status[lane].get('total_cost_usd')} "
                  f"{status[lane].get('subtype')}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
