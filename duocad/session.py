"""1つの文書を持つサーバ側の状態(`Session`)。WebSocketの接続とは独立(接続が切れても文書は残る)。

verbの呼び出し・選択・パラメータ・操作ログ・保存/開くを、1つの文書の上でまとめる。
**イベントループのスレッドだけが触る**前提(別スレッドから入る経路は `duocad/net/tools_on_loop.py` が畳む)。
配信は `duocad/net/ws.py` の仕事で、ここは変更を購読者へ知らせるところまで。配りもの(状態・版・キャッシュ)は
`duocad/view.py` の `DocumentView` が持つ(`session.view`)。

**`duocad/net/` を参照しない**(向きは `net/` -> ここの一方向)。**OCPを直接importしない**(境界はkernel.pyだけ)。
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import functools
import inspect
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional  # Any: Session verb wrappers / listeners

from . import (
    catalog,
    failure_log,
    interference,
    io_step,
    kernel,
    kernel_worker,
    optimize_run,
    query,
    selection,
)
from .autosave import Autosave
from .workspace import CommandState, NoCommand, Workspace, merge_args, shape_ref_bodies, stageable, stageable_verb_names
from . import document_snapshot
from .document import Document, note_ids_in_use
from .document_store import DocumentStore, _RESERVED_WINDOWS_NAMES
from .entry import entries, entry_for, preview_fallback_for
from .measure import inspect_selection, measure_selection
from .oplog import OpLog, verb_handler
from .optimization import Optimization, OptimizationResults
from .paths import DEFAULT_EXPORTS_DIR, DEFAULT_MODELS_DIR
from .speculative import fork, speculative
from .verbs.envelope_regions import boundary_entities as envelope_boundary_entities, envelope_pieces, selected_regions
from .verbs.project_to_sketch import outline_entities, projected_entities, selected_bodies, selected_targets
from .verbs.mirror_sketch import mirrored_entities
from .verbs._common import HYDRATORS, SNAPSHOTS
from .view import DocumentView

from . import (
    brep_geometry as _brep_geometry,
    brep_topology as _brep_topology,
)

class DocumentBusy(RuntimeError):
    """形状最適化を走らせている文書に、文書を変える操作が来た(`Session._edits_document`)。

    最適化は別スレッドで開始時の文書を持ったまま走り、終わりにその文書へ結果を足すので、その間に変えると
    古い条件の形が足される・Undo した条件のまま結果が入る(issue #26)。選択・表示の切り替え・保存・書き出し、
    別のファイルを開いて編集することは通す(結果は走らせた文書のファイルへ届く。`deliver_optimization_result`)。
    """


class NoDocument(ValueError):
    """文書を開いていない(トップ画面)のに、文書を変える操作が来た(`Session._edits_document`)。
    素通しすると最初の変更で自動保存が `untitled-<n>.json` を作り、「何も開いていない」が黙って「無題の文書」になる。
    """


def _history_edge(message: str) -> ValueError:
    """履歴の端での取り消し・やり直し。`envelope_kind` は `net/ws.py` が `error` の封筒に載せる(画面は文言でなく印で灰色の知らせにする)。
    属性名を `kind` にしない(選択の例外が「要る図形の種別」の意味で持っているので、封筒の `kind` に流れ込む)。
    例外名は `ValueError` のまま(MCP の応答が例外名を載せるので、新しい型にすると名前が変わる)。"""
    error = ValueError(message)
    error.envelope_kind = "history_edge"  # type: ignore[attr-defined]
    return error


def _dropped_args(names: list[str]) -> dict:
    """verb / undo / redo の応答に、外した構えの引数の名前を載せる(無ければ載せない)。"""
    return {"dropped_args": names} if names else {}


#: 書き出し先に認める拡張子(小文字。`DocumentStore.resolve_export_path`)。
_STEP_SUFFIXES = (".step", ".stp")
_STL_SUFFIXES = (".stl",)

#: 辺だけを食い、起動中は面を指せない verb(`select_face_boundaries` が選択の面を読み替えてよいのはこの起動中だけ)。
#: 画面の `App.svelte` の `edgeOnlyCommand`(選択の引数の種類が辺だけ)と同じ顔ぶれに揃える。
_EDGE_ONLY_VERBS = frozenset({"fillet", "chamfer"})

def _edits_document(method: Any) -> Any:
    """文書を変える `Session` のメソッドに付ける。形状最適化を走らせている文書なら `DocumentBusy` で断る。
    ブラウザ・MCP・アプリ内AIのどの経路も `Session` のメソッドを通るので、ここ1箇所で全部が止まる。
    """

    @functools.wraps(method)
    def guarded(self: "Session", *args: Any, **kwargs: Any) -> Any:
        self._require_open()
        if self._document_locked():
            raise DocumentBusy(
                f"形状最適化の実行中は文書を変えられない({method.__name__})。"
                "終わるか中断してから操作すること"
            )
        return method(self, *args, **kwargs)

    guarded.edits_document = True  # type: ignore[attr-defined]
    return guarded


#: プレビューできるverb -> (`Session` のメソッド名, 受け取ってよい引数名)。ここに無いverbはプレビューできない
#: (載せてよい条件は `catalog.Command.previewable`)。
PREVIEWABLE_VERBS: dict = catalog.previewable_verbs()


def _projection_ghost(sketch_id: str, entities: list) -> dict:
    """投影のプレビューの幽霊(`preview_envelope_regions` と同じ形。図形が無ければ `pieces=0` で警告色)。"""
    plain = [{"kind": entity["kind"], "params": dict(entity["params"])} for entity in entities]
    return {"sketch_ghost": {"sketch_id": sketch_id, "entities": plain, "pieces": 1 if plain else 0}}


def _tagged(progress: Any, steps: Any) -> Any:
    """進捗の各行に実行の識別子 `run` を付ける(画面は後から届いた前の実行の進捗を、表示を変える前に捨てる)。"""
    if progress is None or steps is None:
        return progress
    return lambda event: progress(dict(event, run=steps.run))

class PreviewJob:
    """別スレッドで走らせるプレビュー1件(`Session.preview_job`)。`run()` はワーカーで、`adopt()` は結果を受け取った後に
    イベントループで呼ぶ。"""

    def __init__(self, run: Any, adopt: Any) -> None:
        self._cancel = threading.Event()
        self._run = run
        self.adopt = adopt

    def run(self):
        with kernel_worker.preview_context(self._cancel):
            if self._cancel.is_set():
                raise ValueError("プレビューを取り消した")
            return self._run()

    def cancel(self) -> None:
        self._cancel.set()


class Session:
    """1つの文書を持つサーバ側の状態。WebSocketの接続とは独立(接続が切れても文書は残る)。"""

    def __init__(
        self,
        deviation: float,
        models_dir: Optional[Path] = None,
        exports_dir: Optional[Path] = None,
        opened: bool = True,
        failures_dir: Optional[Path] = None,
    ) -> None:
        self.document = Document()
        #: verb がカーネルの都合で失敗したときの入力を残す置き場(`failure_log`)。None なら残さない(テスト・スクリプトの既定)。
        self.failures_dir = failures_dir
        #: 文書を開いているか。False がトップ画面で、`self.document` は空のまま持ち、変更操作は `NoDocument` で断る(`_require_open`)。
        #: サーバは閉じて起動し(`mcp_server.main`)、Python から組み立てる側(テスト・スクリプト)は開いて始まる。
        #: 書き換えるのは `_replace_document` と `close_document` だけ。
        self._open = bool(opened)
        self.deviation = float(deviation)
        #: `DocumentView` と保存部品が同じリストへ積む(吸い出す口は `take_warnings()` だけ)。
        self.warnings: list[str] = []
        self.store = DocumentStore(
            DEFAULT_MODELS_DIR if models_dir is None else models_dir,
            DEFAULT_EXPORTS_DIR if exports_dir is None else exports_dir,
            self.warnings,
        )
        #: いま編集しているファイルの名前(`models_dir` 配下のファイル名だけ。無ければ `None`)。これで `save_document` の契約を2つに割り、
        #: 「編集中でないファイルを上書きできる」穴をどのUIからも塞いでいる。
        #: 書き換えるのは `save_document(name)` の成功・`open_document` の成功・`_replace_document` の3箇所だけ。
        self._current_name: Optional[str] = None
        #: 編集中の文書のファイルを最初に書いた時刻(UNIX秒。`OpLog.to_json` の `created`)。`created` を持たない既存ファイルは
        #: None のまま上書きされ続ける(理由は docs/UI.md のファイル一覧の項)。
        self._created: Optional[float] = None
        self._applied_count = 0
        #: 文書を差し替えた回数(`_replace_document` だけが進める)。AI が「前に見た文書と同じか」を確かめる唯一の手がかり
        #: (issue #102)。ファイル名では足りない: 新規→新規・A→B→A・同名の開き直しで名前が一致する。
        self._generation = 0
        self.autosaver = Autosave(self.store)
        #: 今の文書を作るのにかかった時間の見積もり[秒](ログの再生・読んだスナップショットが持っていた値・以後の `apply` の合計)。
        #: 再生・開いた後に測った控え(`snapshot_cost`)が `document_snapshot.MIN_BUILD_SECONDS` 以上なら、自動保存のたびに再生結果も預ける
        #: (小さな文書には作らない)。
        self._build_seconds = 0.0
        #: 読んだスナップショットが持っていた「測った控え」を測るのにかかった時間[秒]と、いまスナップショットに載っている控えの量
        #: (`document_snapshot.capture` の `richness`)。後者は文書を離れるとき、控えが増えていなければ預け直さない目印。
        self._warm_seconds = 0.0
        self._warm_written = 0
        #: 開いたとき読んだファイルの鍵(`prepare_warm` が、開いた後に書き換わったファイルの鍵で預けないために使う)。
        self._opened_digest: Optional[str] = None
        self._snapshot_memo = document_snapshot.Memo()
        #: 起動後に最近の文書のスナップショットを先に作る係(`snapshot_prebuild.Prebuilder`。サーバ(`mcp_server.main`)だけが付ける)。
        #: 開こうとした文書をその係が再生している最中なら、終わるのを待つ。
        self.prebuilder: Any = None
        #: 配りもの。文書を差し替えたら `view.reset()` を呼ぶ(`_replace_document`)。
        self.view = DocumentView(self.document, self.deviation, self.warnings)
        self._listeners: list = []  # 文書が変わったときに呼ぶ購読者(下記 add_listener)
        #: 作業空間(起動中のコマンド・モード。issue #153)。選択・可視性と同じ共有の短命状態で、文書の差し替えで空に戻る。
        self.workspace = Workspace()
        self._suppress_events = 0  # >0 の間は `_emit` が配らない(プレビュー。`preview` 参照)
        self.optimization = Optimization()
        self.optimization_results = OptimizationResults(self.store, self.autosaver)

    @property
    def models_dir(self) -> Path:
        return self.store.models_dir

    @models_dir.setter
    def models_dir(self, value: Path) -> None:
        self.store.models_dir = value

    @property
    def exports_dir(self) -> Path:
        return self.store.exports_dir

    @exports_dir.setter
    def exports_dir(self, value: Path) -> None:
        self.store.exports_dir = value

    # ---------------------------------------------------------------- 変更イベント(上り方向)
    def add_listener(self, callback: Any) -> None:
        """文書が変わったら `callback(applied: dict)` で知らせる(1操作につき1回)。
        コアが変更を発火しアプリ層が購読して描き直す。これが無いと、WebSocket以外の主体(MCPのAI)が文書を変えても
        ブラウザが古い絵を出し続ける。購読者は `Server`(WebSocket)。
        """
        self._listeners.append(callback)

    def remove_listener(self, callback: Any) -> None:
        """購読をやめる。登録されていなければ ValueError。
        `Server` を作り直す運用で古い購読者が残ると、閉じたループへ配信しようとして警告が溜まる。
        """
        self._listeners.remove(callback)

    @property
    def can_undo(self) -> bool:
        """次のundoが通るか。`state_meta()` と MCP の `describe_document` が同じ答えを返すための唯一の出どころ。"""
        return self.document.log.can_undo

    @property
    def applied_count(self) -> int:
        """verbを適用した回数(undo / redo では動かない・単調増加)。

        `state_meta()` と MCP の `describe_document` の唯一の出どころ。操作ログの長さではない(undoで減るので、
        「undoで保存時点へ戻した文書」と「undoしてから別のverbを打った文書」が同じ値になる)。
        `web/src/App.svelte` の保存済み判定は、この「動かない」意味に依存している(そちらへ揃える)。
        `preview()` は投機実行のあいだ `_applied_count` を退避して戻すので、プレビューでこの値は動かない。
        """
        return self._applied_count

    @property
    def current_name(self) -> Optional[str]:
        """いま編集中のファイル名(`models_dir` 配下、無ければ `None`)。`state()["current_name"]` と同じ値。"""
        return self._current_name

    @property
    def generation(self) -> int:
        """文書の世代(開く・新規・閉じる・削除で閉じる・最適化結果の差し替えで1つ進む。verb・undo では動かない)。"""
        return self._generation

    @property
    def document_open(self) -> bool:
        """文書を開いているか(False = トップ画面)。`state()["document_open"]` と同じ値。"""
        return self._open

    def _require_open(self) -> None:
        if not self._open:
            raise NoDocument(
                "文書を開いていない(トップ画面で「新規」か既存の文書を選んでから操作する)"
            )

    def _emit(self, applied: dict) -> dict:
        """購読者へ変更を知らせて `applied` をそのまま返す(呼び出し側は `return self._emit(...)`)。

        1人の購読者が落ちても他へ配り、操作は成功のままにする(確定した変更は巻き戻せない)。落ちたことは警告に残す。
        プレビュー中(`_suppress_events`)は誰にも配らない: 投機的に実行したverbも通るので、止めないと確定していない形が
        全クライアントへ配信され、MCPが実在しない中間状態を読む。呼び出し経路に関わらず止まるようここに置いてある
        (`Server._dispatching` の二重配信よけはWebSocket経由にしか効かない)。
        """
        if self._suppress_events:
            return applied
        # 文書が変わったら配る前にディスクへ書く(1操作ごとの自動保存。issue #5)。対象は verb の応答(`verb` キー)だけで、
        # 選択・可視性(`change` キー)は載らない。WebSocket・MCP・形状最適化のどの経路も通る唯一の合流点。
        # 配る前に書くのは、配りもの(`state.saved` / `current_name`)が保存の結果を含むため。
        if "verb" in applied:
            self.autosave()  # 画面の操作では書き込みだけ後ろへ回る(`background_autosave`)
        for callback in list(self._listeners):
            try:
                callback(applied)
            except Exception as error:
                self.warnings.append(f"変更イベントの配信に失敗: {type(error).__name__}: {error}")
        return applied

    # ---------------------------------------------------------------- 配りもの(`DocumentView` への委譲)
    # 実体は `duocad/view.py`。ここは1行の委譲だけ。`can_undo` / `applied_count` / 「プレビュー中か」の持ち主は
    # `Session` なので、委譲のときにこちらから渡す(`view` は `Session` を見ない)。
    def _view_inputs(self) -> dict:
        """`view` が封筒に載せる値のうち、**持ち主が `Session` のもの**。"""
        return {
            "can_undo": self.can_undo,
            "applied_count": self.applied_count,
            "previewing": bool(self._suppress_events),
        }

    def state(self) -> dict:
        """アプリ層へ渡す全状態(`DocumentView.state`)。**geometryを含む(重い)**。"""
        return self._with_current_name(self.view.state(**self._view_inputs()))

    def state_meta(self) -> dict:
        """`state()` の軽量版(`DocumentView.state_meta`)。配信のたびに呼ばれる口。"""
        return self._with_current_name(self.view.state_meta(**self._view_inputs()))

    def _with_current_name(self, state: dict) -> dict:
        """配りものに、いま編集しているファイル名・保存状態(`saved`)・開いているかを足す(`view` の持ち物ではない)。

        `state()` と `state_meta()` の両方を通すのは、片方だけに載って「`get_state` では見えるのに配信では見えない」を
        防ぐため。載せないとリロードで名前だけ失われ、ヘッダが「(無題)」のまま自動保存と Ctrl+S が現在のファイルへ書き続ける。
        """
        state["current_name"] = self._current_name
        state["saved"] = self.saved
        state["document_open"] = self._open
        state["generation"] = self._generation
        state.update(self.workspace.to_state())
        return state

    def delta(self, known_revisions: dict, defer: frozenset = frozenset()) -> dict:
        """クライアントが持っている版との差分(`DocumentView.delta`)。"""
        return self.view.delta(known_revisions, defer)

    def refinement_jobs(self) -> list:
        """ループの外で測る分(`DocumentView.refinement_jobs`)。"""
        return self.view.refinement_jobs()

    def adopt_refinement(self, body_id: str, shape: Any, groups: dict, measured: dict) -> bool:
        """ループの外で測った面を覚える(`DocumentView.adopt_refinement`)。"""
        return self.view.adopt_refinement(body_id, shape, groups, measured)

    def geometry(self, body_id: str) -> dict:
        """1Bodyのテセレーション結果(`DocumentView.geometry`)。"""
        return self.view.geometry(body_id)

    def edges(self, body_id: str) -> dict:
        """1Bodyの辺の折れ線(`DocumentView.edges`)。"""
        return self.view.edges(body_id)

    def edge_chains(self, body_id: str, edge_indices: list) -> dict:
        """1Bodyの辺の連なり(`DocumentView.edge_chains`)。"""
        return self.view.edge_chains(body_id, edge_indices)

    def face_chains(self, body_id: str, face_indices: list) -> dict:
        """1Bodyの丸めの連なり(`DocumentView.face_chains`)。"""
        return self.view.face_chains(body_id, face_indices)

    def vertices(self, body_id: str) -> dict:
        """1Bodyの頂点の座標(`DocumentView.vertices`)。"""
        return self.view.vertices(body_id)

    def sketch_guides(self, sketch_id: str) -> dict:
        """スケッチの平面とボディの交わり(`DocumentView.sketch_guides`)。"""
        return self.view.sketch_guides(sketch_id)

    def set_view_resolution(
        self,
        world_per_pixel: float,
        size_hint: float = 0.0,
        focus=None,
    ) -> bool:
        """ビューポートのズームに合わせて目標のテセレーション精度を決め直す。文書は変わらない(ログにもundoにも載らない)。
        戻り値が True のときだけ配信し直せばよい(`duocad/net/ws.py`)。`self.deviation`(STL書き出しが使う)は動かさない。
        `focus` は face単位の高精度化(`{body_id: [面添字]}`)。省略すれば全面が細かい側(`DocumentView.set_view_resolution`)。
        """
        return self.view.set_view_resolution(world_per_pixel, size_hint, focus)

    def body_meta(self, body) -> dict:
        """1Bodyぶんの軽量な状態(`DocumentView.body_meta`)。MCPの `bodies[]` もここを通る。"""
        return self.view.body_meta(body)

    def body_revision(self, body_id: str) -> int:
        """そのBodyの版(`DocumentView.body_revision`)。"""
        return self.view.body_revision(body_id)

    # ---------------------------------------------------------------- 選択の全リセット
    def _reset_selection_if_needed(self, verb: str) -> None:
        """形を変えるverbの確定後、選択を全リセットする。カタログの `resets_selection` が正(`duocad/catalog.py`)。
        面・辺・領域の添字は形状変更で壊れるので、後継を当てにいかず全部空にする。呼び出し側は成功した後にだけ呼ぶ。
        プレビュー(`speculative()`)の中では抜けるときに選択ごと巻き戻るので効かない。
        """
        command = catalog.BY_NAME.get(verb)
        if command is not None and command.resets_selection:
            selection.clear_selection(self.document)

    # ---------------------------------------------------------------- 操作
    def set_visible(self, body_id: str, visible: bool, client_op: Optional[int] = None) -> dict:
        """パーツ一覧からの表示・非表示切り替え。コアの `selection.set_visible` を呼ぶだけ(docs/DESIGN_DECISIONS.md「層の分け方」)。

        verbではないので操作ログに積まれず、undo / redo では戻らない(理由は `selection.set_visible`)。
        選択と同じ `change` 系のイベントを発火する(verbの `applied` とはキーで区別):

            {"change": "visibility", "body_id": .., "visible": .., "previous": .., "changed": ..,
             "client_op": int | None}

        効果は配信される状態の `bodies[].visible` に載る。存在しない `body_id` は `KeyError`(documentは変更しない)。
        """
        changed = selection.set_visible(self.document, body_id, bool(visible))
        return self._emit({"change": "visibility", "client_op": client_op, **changed})

    def set_sketch_visible(
        self, sketch_id: str, visible: bool, client_op: Optional[int] = None
    ) -> dict:
        """ブラウザのスケッチ一覧からの表示・非表示切り替え(`selection.set_sketch_visible`。`set_visible` と同じ形)。
        イベントは `sketch_id` を持つ `{"change": "visibility", ...}`。存在しない `sketch_id` は `KeyError`。
        """
        changed = selection.set_sketch_visible(self.document, sketch_id, bool(visible))
        return self._emit({"change": "visibility", "client_op": client_op, **changed})

    # ---------------------------------------------------------------- 共有される選択集合
    # `set_visible` と同じ上り方向に乗せる: 変更 → `Session._emit` → `add_listener` の購読者(`Server._on_core_change`) → 全接続へ配信。
    # `state_meta()` に `"selection"` を載せない限りAIが書き換えた選択は画面へ届かない(MCP起点の変更では `applied` を落として配る)ので、
    # イベントと状態の両方を通す。
    # 発火するイベント(選択はverbではないので `applied` とはキーで区別): {"change": "selection",
    #   "selection": {"items": [...], "count": int}, "client_op": int | None}
    # 戻り値: 変更する4つは `self._emit(...)` の戻り(発火したイベントそのもの)、`get_selection` だけは発火せず
    # `Selection.to_dict()`(`{"items","count"}`)を返す。この2つは形が違うので `["selection"]` を挟むかどうかを取り違えないこと。
    def get_selection(self) -> dict:
        """現在の選択集合を素の値で返す(`Selection.to_dict()`)。発火はしない。"""
        return selection.get_selection(self.document).to_dict()

    def measure(self) -> dict:
        """いまの選択を測る(`measure.measure_selection`)。MCP の `measure` と WebSocket の `measure` が同じ計算を通る。"""
        return measure_selection(self)

    def interference_job(self, clearance: Any = 0.0, request_id: Any = None) -> "interference.Job":
        """干渉チェックを開始時の文書で確定する(`interference.make_job`)。計算は呼び手が別スレッドで `run(render)` する。文書は変えない。"""
        self._require_open()
        revision = f"{self._generation}.{self._applied_count}.{len(self.document.log.entries)}"
        return interference.make_job(self.document, revision, clearance, deviation=self.view.view_deviation, request_id=request_id)

    def check_interference(self, clearance: Any = 0.0) -> dict:
        """干渉チェックをこのスレッドで走らせる(MCP。描画用の三角形は付けない)。WebSocket は `interference_job` をワーカーで走らせる。"""
        return self.interference_job(clearance).run(False)

    def inspect_selection(self) -> Optional[dict]:
        """選択がちょうど1項目ならその寸法、それ以外は None(`measure.inspect_selection`。画面の選択情報の表示)。"""
        return inspect_selection(self)

    def set_selection(
        self,
        refs: Optional[list] = None,
        predicate: Optional[dict] = None,
        client_op: Optional[int] = None,
    ) -> dict:
        """選択を置き換え、変更イベントを発火して**そのイベント**を返す。"""
        selection.set_selection(self.document, refs=refs, predicate=predicate)
        return self._emit(self._selection_event(client_op))

    def modify_selection(
        self,
        add: Optional[list] = None,
        remove: Optional[list] = None,
        client_op: Optional[int] = None,
        add_predicate: Optional[dict] = None,
        remove_predicate: Optional[dict] = None,
    ) -> dict:
        """差分編集。足し引きして、変更イベントを発火して**そのイベント**を返す。"""
        selection.modify_selection(
            self.document,
            add=() if add is None else add,
            remove=() if remove is None else remove,
            add_predicate=add_predicate,
            remove_predicate=remove_predicate,
        )
        return self._emit(self._selection_event(client_op))

    def select_face_boundaries(self, client_op: Optional[int] = None) -> dict:
        """選択の面を外し、その外周の辺を連なりまで広げて足す(`DocumentView.face_edges`)。変更イベントを返す。

        画面が、面を選んだままフィレット・面取り(辺だけを食い、起動中は面を指せない)を起動したときに送る。
        外すのと足すのを1回の選択の変更で行う: 画面で応答を待って足すと、待つ間の確定・中断・切断・別の画面の形の変更が
        それぞれ古い添字や漏れを生んだ。辺を持たないボディ(メッシュ・隠したもの・形の無いもの)の面は外すだけ。
        起動中の verb が辺だけを食うもの(`_EDGE_ONLY_VERBS`)でなければ何も変えない: 繋ぎ直した画面は新しい状態が届く前に
        古い起動を根拠に送りうるので、別の画面が起動した面を食う verb の選択を読み替えてはいけない。
        """
        current = self.workspace.command
        if current is None or current.verb not in _EDGE_ONLY_VERBS:
            return self._emit(self._selection_event(client_op))
        faces = selection.selected_items(self.document, kind="face")
        add: list = []
        for body_id in dict.fromkeys(item["body"] for item in faces):
            body = self.document.get_body(body_id)
            if body.mesh is not None or body.shape is None or not body.visible:
                continue
            indices = [int(item["index"]) for item in faces if item["body"] == body_id]
            add.extend(
                {"body": body_id, "kind": "edge", "index": index}
                for index in self.view.face_edges(body_id, indices)["boundary_edges"]
            )
        selection.modify_selection(self.document, add=add, remove=faces)
        return self._emit(self._selection_event(client_op))

    def select_sharp_edges(self, angle: Any = 180.0, client_op: Optional[int] = None) -> dict:
        """見えているソリッド全部から、二面角が `angle` 度より鋭い辺を選び、選択を置き換える(`selection.select_sharp_edges`)。
        変更イベントを返す。

        verb ではない(操作ログに載らず undo でも戻らない。選択の編集と同じ)。人も AI も同じこの入口を通る。
        """
        selection.select_sharp_edges(self.document, angle, self.view.sharp_edge_angles)
        return self._emit(self._selection_event(client_op))

    def toggle_selection(self, refs: list, client_op: Optional[int] = None) -> dict:
        """参照ごとにあれば外し無ければ足す。変更イベントを発火して**そのイベント**を返す。"""
        selection.toggle_selection(self.document, refs)
        return self._emit(self._selection_event(client_op))

    def clear_selection(self, client_op: Optional[int] = None) -> dict:
        """選択を空にする。変更イベントを発火して**そのイベント**を返す。"""
        selection.clear_selection(self.document)
        return self._emit(self._selection_event(client_op))

    def _selection_event(self, client_op: Optional[int]) -> dict:
        """選択変更イベントのペイロード(`set_visible` と同じく `_emit` へ渡す形)。"""
        return {
            "change": "selection",
            "selection": selection.get_selection(self.document).to_dict(),
            "client_op": client_op,
        }

    # ---------------------------------------------------------------- 作業空間(起動中のコマンド・モード。issue #153)
    # 選択・可視性と同じ共有の短命状態(`duocad/workspace.py`)。verb ではないので操作ログに載らず undo でも戻らない。
    # 人(画面のツールバー・入力欄・Esc・Enter・スケッチへの出入り)も AI も同じメソッドを通り、出所は持たない。
    def begin_command(self, verb: Any, args: Optional[dict] = None, client_op: Optional[int] = None) -> dict:
        """verb を起動して how を集め始める(画面のツールバーのクリックと同じ)。変更イベント `change: "command"` を返す。

        起動できるのはスケッチとフィーチャの verb(`workspace.stageable`)。別の verb が起動中なら置き換え、そのとき選択を
        空にする(別の verb へ移るのは前の verb の終わり。docs/DESIGN_DECISIONS.md「隠したボディ・選択・可視性」)。同じ verb
        の起動し直しは引数を置き直すだけで選択は残す。`args` に `sketch_id` があれば、そのスケッチの編集モードへ入る
        (AI がスケッチの verb を構えたとき、人の画面がそのスケッチへ入るため)。
        """
        self._require_open()
        command = catalog.BY_NAME.get(verb)
        if command is None or not stageable(command):
            raise ValueError(
                f"{verb!r} は起動できる verb ではない(起動して引数を集めるのはスケッチとフィーチャの verb: "
                f"{', '.join(stageable_verb_names())})"
            )
        staged = merge_args(command, {}, args or {})
        sketch_id = staged.get("sketch_id")
        if sketch_id is not None and not self._has_sketch(sketch_id):
            raise KeyError(f"no such sketch: {sketch_id!r}")
        # ここから下は失敗しない(検査を全部済ませてから状態を変える。途中で落ちると選択だけ消えて配信もされない)。
        current = self.workspace.command
        if current is not None and current.verb != verb:
            selection.clear_selection(self.document)
        if sketch_id is not None:
            self._apply_mode({"kind": "sketch", "sketch_id": sketch_id})
        self.workspace.command = CommandState(verb=verb, args=staged)
        self.workspace.bump()
        return self._emit(self._command_event(client_op))

    def set_command_args(self, args: Optional[dict] = None, client_op: Optional[int] = None) -> dict:
        """起動中の verb の引数を併合する(入力欄に打つのと同じ)。`None` の値はそのキーを外す。必須は見ない。"""
        current = self._require_command()
        current.args = merge_args(catalog.BY_NAME[current.verb], current.args, args or {})
        self.workspace.bump()
        return self._emit(self._command_event(client_op))

    def end_command(self, client_op: Optional[int] = None) -> dict:
        """起動中の verb を確定せずに畳む(Esc)。**コマンドが終わったら選択も全解除**(2026-10-03 本人決定。誰が終えても同じに
        するためここ1箇所で行う)。無起動なら何もせずイベントだけ返す。
        """
        if self.workspace.command is not None:
            self.workspace.command = None
            selection.clear_selection(self.document)
            self.workspace.bump()
        return self._emit(self._command_event(client_op))

    def apply_command(self, args: Optional[dict] = None) -> dict:
        """起動中の verb を今の選択と引数で確定する(Enter)。応答は verb の封筒(`apply` と同じ)。

        必須は画面と同じ厳しさ(`Command.staged_schema`)。スケッチの verb で `sketch_id` が無ければ編集中のスケッチを入れる
        (画面が自分のモードから補っていた分をここへ寄せる)。成功すれば `_settle_workspace` がコマンドを畳み、失敗すれば
        構えたまま残る(OCCT のフィレットは半径次第で失敗するので「近くの値で打ち直す」が要る)。
        """
        current = self._require_command()
        command = catalog.BY_NAME[current.verb]
        merged = merge_args(command, current.args, args or {})
        if (
            "sketch_id" not in merged
            and any(p.name == "sketch_id" and p.required for p in command.params)
            and self.workspace.editing_sketch() is not None
        ):
            merged["sketch_id"] = self.workspace.editing_sketch()
        problem = catalog.check_arguments(command.staged_schema(), merged)
        if problem is not None:
            raise ValueError(problem)
        return self.apply(current.verb, merged)

    def enter_sketch(self, sketch_id: Any, client_op: Optional[int] = None) -> dict:
        """既存のスケッチの編集モードへ入る。変更イベント `change: "mode"` を返す。無いスケッチは KeyError。"""
        self._require_open()
        if not self._has_sketch(sketch_id):
            raise KeyError(f"no such sketch: {sketch_id!r}")
        self._apply_mode({"kind": "sketch", "sketch_id": sketch_id})
        return self._emit(self._mode_event(client_op))

    def leave_sketch(self, client_op: Optional[int] = None) -> dict:
        """スケッチの編集モードから通常へ戻る(他のモードなら何もしない)。"""
        self._require_open()
        if self.workspace.mode.get("kind") == "sketch":
            self._apply_mode({"kind": "idle"})
        return self._emit(self._mode_event(client_op))

    def enter_optimize(self, client_op: Optional[int] = None) -> dict:
        self._require_open()
        self._apply_mode({"kind": "optimize"})
        return self._emit(self._mode_event(client_op))

    def leave_optimize(self, client_op: Optional[int] = None) -> dict:
        self._require_open()
        if self.workspace.mode.get("kind") == "optimize":
            self._apply_mode({"kind": "idle"})
        return self._emit(self._mode_event(client_op))

    def _require_command(self) -> CommandState:
        current = self.workspace.command
        if current is None:
            raise NoCommand("起動中のコマンドが無い(begin_command で verb を起動してから)")
        return current

    def _has_sketch(self, sketch_id: Any) -> bool:
        return any(item.id == sketch_id for item in self.document.sketches)

    def _apply_mode(self, mode: dict) -> None:
        """モードを置き換える。変わるときは集めかけのコマンドを畳み(モードをまたいで引数を持ち越さない。画面の
        `{#key mode.kind}` と同じ)、行き先で使えない選択を外す: スケッチに入るときの別のスケッチの図形(点・線)と、
        最適化モード以外でのボディ参照(保持/除外の割り当てにしか使えない)。面・辺・頂点・領域はどのモードでも残し、
        スケッチの図形もスケッチの外へ出るときは残す(通常モードでは全スケッチの図形を指せる。docs/DESIGN_DECISIONS.md
        「見えるものはすべてさわれる」)。
        """
        if self.workspace.mode == mode:
            return
        next_sketch = mode.get("sketch_id")
        unusable = [
            item
            for item in selection.get_selection(self.document).items
            if ("sketch" in item and "entity" in item and next_sketch is not None and item["sketch"] != next_sketch)
            or (item.get("kind") == "body" and mode.get("kind") != "optimize")
        ]
        if unusable:
            # 内部データを外すだけ。`modify_selection` は隠したボディ/スケッチを指す項目で検査が落ち、モードが切り替わらない。
            selection.remove_items(self.document, unusable)
        self.workspace.mode = dict(mode)
        self.workspace.command = None
        self.workspace.bump()

    def _staged_shapes(self) -> dict:
        """構えたコマンドの引数が形の添字(面・辺・頂点の番号)で指しているボディの、いまの形。undo / redo / verb の適用の前に控え、
        `_settle_workspace` が後の形と見比べる(形が変わると添字が今の形の別の部分を指す)。"""
        command = self.workspace.command
        if command is None:
            return {}
        return {body_id: self._shape_of(body_id) for ids in shape_ref_bodies(command.args).values() for body_id in ids}

    def _shape_of(self, body_id: str) -> Optional[tuple]:
        try:
            body = self.document.get_body(body_id)
        except KeyError:
            return None
        return (body.shape, body.mesh)

    def _shape_changed(self, body_id: str, before: Optional[tuple]) -> bool:
        """`_shape_of` が控えた形から差し替わったか。形の同一性で見る(`==` は OCCT の同一判定を呼ぶので使わない)。"""
        now = self._shape_of(body_id)
        if before is None or now is None:
            return before is not now
        return now[0] is not before[0] or now[1] is not before[1]

    def _settle_workspace(self, verb: Optional[str], extra: Optional[dict], staged: Optional[dict] = None) -> list[str]:
        """verb の適用・undo・redo の後で作業空間を整える(配る前に呼ぶ: 配信する状態に反映させる)。
        形が変わったボディの面・辺・頂点を指していた構えの引数を外し、その引数名を返す(画面が1行で知らせる)。

        - 構えていた verb が確定したら畳む。一発の verb(`fillet(radius)` / 画面の Enter)が同じ名前で通ったときも同じ。
          別の verb なら触らない(その verb の選択リセットで対象は消えるが、起動は人の意思なので勝手に閉じない)
        - スケッチを作ったら**誰が作っても**そのスケッチへ入る(画面が自分の操作の成功でだけ入っていた分をここへ寄せる)
        - 編集中のスケッチが消えたら(削除・undo)通常へ戻る

        プレビュー(投機実行)の間は触らない —— 投機的に通った verb で構えを畳むと、確定していないのに画面の欄が消える。
        """
        if self._suppress_events:
            return []
        changed = False
        dropped: list[str] = []
        if self.workspace.command is not None and self.workspace.command.verb != verb and staged:
            for name, ids in shape_ref_bodies(self.workspace.command.args).items():
                if any(body_id in staged and self._shape_changed(body_id, staged[body_id]) for body_id in ids):
                    dropped.append(name)
            for name in dropped:
                del self.workspace.command.args[name]
            changed = bool(dropped)
        if self.workspace.command is not None and self.workspace.command.verb == verb:
            self.workspace.command = None
            changed = True
        created = (extra or {}).get("sketch_id") if verb in ("sketch_create", "sketch_create_offset") else None
        if created is not None:
            # 編集中だった別のスケッチの図形の選択は、`enter_sketch` と同じくここで外れる。
            self._apply_mode({"kind": "sketch", "sketch_id": created})
        editing = self.workspace.editing_sketch()
        if editing is not None and not self._has_sketch(editing):
            self.workspace.mode = {"kind": "idle"}
            self.workspace.command = None
            changed = True
        if changed:
            self.workspace.bump()
        return dropped

    def _command_event(self, client_op: Optional[int]) -> dict:
        return {"change": "command", "command": self.workspace.command_state(), "client_op": client_op}

    def _mode_event(self, client_op: Optional[int]) -> dict:
        return {"change": "mode", "mode": dict(self.workspace.mode), "client_op": client_op}

    # ---------------------------------------------------------------- B: プレビュー(投機的実行)
    @_edits_document
    def preview(self, verb: str, args: Optional[dict] = None) -> dict:
        """verbを投機的に実行して形だけ測り、文書を元へ戻す(巻き戻しは `duocad.speculative.speculative`)。操作ログにも
        イベントにも出ない。

        戻り値:
            {"verb": str,
             "bodies": [{"body_id","name","face_count","volume","geometry"}, ...],
             "removed_bodies": [body_id, ...],
             "removal": [{"body_id","geometry"}, ...]}

        `bodies` は形が変わった可視のBodyだけ。`removed_bodies` は確定すると文書から消えるBody(join で融合される相手。
        画面は本物を隠す)。`removal` は `bodies` のうち削られる部分があるものの、その部分(`変える前 − 変えた後`。
        `catalog.Command.preview_removal` の verb だけ。画面は赤いゴーストで重ねる)。`geometry` は `state`/`delta` の同名フィールドと同じ形。
        プレビューできるverbは `PREVIEWABLE_VERBS` のものだけ(ソケットの文字列で任意のメソッドを呼べる作りにしない)。
        `_applied_count` は自分で退避する(`speculative` が戻すのは文書だけ)。テセレーションは `view` を通さず
        `kernel.tessellate` を直に呼ぶ(`view` のキャッシュを投機的な形で汚さないため)。剪定は `_view_inputs()` の `previewing` が止める。
        """
        method_name, values = self._preview_arguments(verb, args)
        try:
            return self._previewed(verb, method_name, values)
        except BaseException as error:
            failure_log.record(self.failures_dir, phase="preview", verb=verb, args=values, document=self.document, error=error)
            raise

    def _previewed(self, verb: str, method_name: str, values: dict) -> dict:
        if catalog.BY_NAME[verb].preview_session is not None:
            # 文書を変えずに結果だけ計算するメソッドなので投機実行で包まない。
            return {"verb": verb, "bodies": [], "removed_bodies": [], "removal": [], **getattr(self, method_name)(**values)}

        before = {id(body): body.shape for body in self.document.bodies}
        before_ids = [body.id for body in self.document.bodies]
        shows_removal = catalog.BY_NAME[verb].preview_removal
        deviation, angular = self.view.view_deviation, self.view.view_angular_deflection
        removed: list[str] = []
        applied_count = self._applied_count
        bodies_out: list[dict] = []
        removal: list[dict] = []
        self._suppress_events += 1
        try:
            with speculative(self.document), kernel_worker.preview_context():
                getattr(self, method_name)(**values)
                for body in self.document.bodies:
                    if not body.visible or body.shape is None:
                        continue
                    if before.get(id(body)) is body.shape:
                        continue  # 形が変わっていないBodyは送らない(差分送信と同じ判断)
                    bodies_out.append({
                        "body_id": body.id,
                        "name": body.name,
                        "face_count": _brep_topology.face_count(body.shape),
                        "volume": query.volume(body.shape),
                        # プレビューも画面の粗さで測る(本物のBodyと並べて出るので、土台の粗さのままだと確定の前後で滑らかさが跳ねる)。
                        "geometry": kernel.tessellate(body.shape, deviation, angular),
                    })
                    if shows_removal and before.get(id(body)) is not None:
                        part = _removal(body.id, before[id(body)], body.shape, deviation, angular)
                        if part is not None:
                            removal.append(part)
                removed = _removed_ids(before_ids, self.document.bodies)
        finally:
            self._suppress_events -= 1
            self._applied_count = applied_count
        return {"verb": verb, "bodies": bodies_out, "removed_bodies": removed, "removal": removal}

    @staticmethod
    def _preview_arguments(verb: str, args: Optional[dict]) -> tuple:
        """プレビューできる verb か・受け取る引数かを確かめ、`(Session のメソッド名, 引数)` を返す。"""
        if verb not in PREVIEWABLE_VERBS:
            raise ValueError(
                f"verb {verb!r} はプレビューできない"
                f"(登録済み: {sorted(PREVIEWABLE_VERBS)})"
            )
        method_name, allowed = PREVIEWABLE_VERBS[verb]
        values = dict(args or {})
        unknown = sorted(set(values) - set(allowed))
        if unknown:
            raise ValueError(f"verb {verb!r} が受け取らない引数: {unknown}(受け取るのは {list(allowed)})")
        return method_name, values

    @_edits_document
    def preview_job(self, verb: str, args: Optional[dict] = None) -> Optional["PreviewJob"]:
        """`preview` を**別スレッドで**計算する形(`net/ws.py`。issue #168)。文書の写し(`speculative.fork`。形は深い写し)を
        いまここで作り、`PreviewJob.run()` がその写しへ verb を掛けて `preview` と同じ戻り値を返す。元の文書には触らないので、
        計算中もイベントループは他の要求を捌ける。

        文書を変えずに結果だけ計算する verb(`preview_session`。軽い)は `None` を返す(呼び手が `preview` をその場で呼ぶ)。
        粗さ(偏差・角度偏差)はいまの値を控える。投機実行の結果は `PreviewJob.adopt()` で元の形の結果として覚え直す
        (確定が同じ計算をしない。`kernel.adopt_results`)。

        verb が形を断り(`kernel_worker.Refused`)、その verb にプレビューの代案(`entry.preview_fallback`)があれば、代案を掛けた
        写しを測り、戻り値に `"suggestion"`(代案の関数が返したもの)を足す。画面はそれを見せ、確定は本人がする。
        """
        _method_name, values = self._preview_arguments(verb, args)
        if catalog.BY_NAME[verb].preview_session is not None:
            return None
        twin, pairs = fork(self.document, kernel.copy_shape)
        copies = {id(copy): copy for _original, copy in pairs}
        deviation = self.view.view_deviation
        angular = self.view.view_angular_deflection
        function = entry_for(verb)
        # 写しの面は元の形と同じ添字(`fork`)なので、結果に残った面は元の形で測った三角形を借りられる。いまここで写しを取る
        # (計算はワーカーで走り、その間もループが元の形を測る)。下限に張り付いたズームでは借りない(1回で測る規則。`view`)
        inputs = dict(zip((body.id for body in self.document.bodies if body.shape is not None), pairs))
        before_ids = [body.id for body in self.document.bodies]
        for original, copy in pairs:  # 写しは幾何がそのままなので体積も同じ(verb の検査が積分し直さない)
            known = _brep_geometry.known_volume(original)
            if known is not None:
                _brep_geometry.note_volume(copy, known)
        lent = {} if self.view.floored else {
            body_id: self.view.measured_faces(body_id, original, (deviation, angular)) for body_id, (original, _copy) in inputs.items()
        }

        shows_removal = catalog.BY_NAME[verb].preview_removal
        measured: list = []  # (ボディ, 形, 三角形) — 確定後の配信で使い回す(`adopt`)
        returned: list = []  # (ボディ, 元の形, 結果の形, {元の添字: 結果の添字}) — 残った面で測ったもの(`DocumentView.return_kept_faces`)

        def run() -> dict:
            suggestion = None
            try:
                function(twin, **values)
            except kernel_worker.Refused as refusal:
                fallback = preview_fallback_for(verb)
                try:
                    suggestion = None if fallback is None else fallback(twin, **values)
                except ValueError:
                    suggestion = None  # 代案探しの失敗(子の異常・取り消し)は、元の断りとして返す
                if suggestion is None:
                    raise refusal
            bodies_out: list[dict] = []
            removal: list[dict] = []
            for body in twin.bodies:
                if not body.visible or body.shape is None:
                    continue
                if copies.get(id(body.shape)) is body.shape:
                    continue  # 形が変わっていないBodyは送らない(`preview` と同じ)
                reuse: dict = {}
                kept: list = []
                held = inputs.get(body.id)
                if held is not None:
                    kept = kernel.kept_pairs(body.shape, held[1])
                    kernel.note_kept_faces(body.shape, held[1], kept)  # 確定で元の形へ付け替わる(`kernel.adopt_results`)
                    borrowed = lent.get(body.id) or {}
                    reuse = {position: borrowed[index] for position, index in kept if index in borrowed}
                geometry = kernel.tessellate_reusing(body.shape, deviation, angular, reuse)
                measured.append((body.id, body.shape, geometry))
                if held is not None and body.id in lent:
                    returned.append((body.id, held[0], body.shape, {index: position for position, index in kept if position not in reuse}))
                bodies_out.append({
                    "body_id": body.id,
                    "name": body.name,
                    "face_count": _brep_topology.face_count(body.shape),
                    "volume": query.volume(body.shape),
                    "geometry": geometry,
                })
                if shows_removal and held is not None:
                    # 前の形は写しの側(`held[1]`)で取る: 元の形はイベントループが同時に測っている(`kernel.copy_shape`)
                    part = _removal(body.id, held[1], body.shape, deviation, angular)
                    if part is not None:
                        removal.append(part)
            removed = _removed_ids(before_ids, twin.bodies)
            result = {"verb": verb, "bodies": bodies_out, "removed_bodies": removed, "removal": removal}
            if suggestion is not None:
                result["suggestion"] = suggestion
            return result

        def adopt() -> None:
            kernel.adopt_results(pairs)
            # 確定は覚えた結果の形そのものを使う(`kernel.remembered`)ので、その形の三角形として覚えさせる
            for body_id, shape, geometry in measured:
                self.view.seed_faces(body_id, shape, deviation, angular, geometry)
            for body_id, original, shape, sources in returned:
                self.view.return_kept_faces(body_id, original, shape, (deviation, angular), sources)

        def recorded() -> dict:
            # verb が通った後の三角形分割で落ちると写しは verb を掛けた後の文書なので、掛ける前の操作ログと選択へ戻してから残す
            log, items = twin.log._snapshot(), list(twin.selection.items)
            try:
                return run()
            except BaseException as error:
                twin.log._restore(log)
                twin.selection.items = items
                failure_log.record(self.failures_dir, phase="preview", verb=verb, args=values, document=twin, error=error)
                raise

        return PreviewJob(recorded, adopt)

    @_edits_document
    def undo(self) -> dict:
        """直前の操作を取り消す。"""
        if not self.document.log.entries:
            raise _history_edge("取り消せる操作が無い")
        staged = self._staged_shapes()
        operation = self.document.log.undo(self.document)
        if operation is None:
            raise _history_edge("取り消せる操作が無い")
        self._reset_selection_if_needed("undo")
        dropped = self._settle_workspace(None, None, staged)
        return self._emit({"verb": "undo", "seq": operation.seq, "undone": operation.verb, **_dropped_args(dropped)})

    @_edits_document
    def roll_back(self, length: int) -> dict:
        """操作ログを `length` 本の位置まで戻し、やり直しの尾も捨てる(`run_script` が失敗したときの全部取り消し)。

        配信と自動保存は最後に1回だけ(`undo` を繰り返すと1回ごとに書く)。取り消しが途中で落ちたときも、そこまでの変化は配って
        から例外を上げる(画面が古いまま残らない)。何も取り消さなかったら配らない。
        """
        log = self.document.log
        before = log.entries
        staged = self._staged_shapes()
        failure: Optional[Exception] = None
        try:
            log.rollback_to(self.document, length)
        except Exception as error:  # noqa: BLE001 —— 履歴が動いた分だけ配ってから上げ直す
            failure = error
        undone = len(before) - len(log.entries)
        if undone:
            self._reset_selection_if_needed("undo")
            dropped = self._settle_workspace(None, None, staged)
            last = before[len(log.entries)]
            self._emit({"verb": "undo", "seq": last.seq, "undone": last.verb, "rolled_back": undone, **_dropped_args(dropped)})
        if failure is not None:
            raise failure
        return {"rolled_back": undone}

    @_edits_document
    def redo(self) -> dict:
        staged = self._staged_shapes()
        operation = self.document.log.redo(self.document)
        if operation is None:
            raise _history_edge("やり直せる操作が無い")
        self._reset_selection_if_needed("redo")
        dropped = self._settle_workspace(None, None, staged)
        return self._emit({"verb": "redo", "seq": operation.seq, "redone": operation.verb, **_dropped_args(dropped)})

    # ---------------------------------------------------------------- verb の適用
    def apply(self, verb: str, args: Optional[dict] = None) -> dict:
        """verb を1つ適用し、変更イベントを発火して、そのイベントを返す。verb を掛ける唯一の口。

        WebSocket・MCP とアプリ内 AI(`mcp_server.DocumentTools`)・`session.fillet(2.0)` の形の呼び出し(末尾の `_verb_method`)が
        全部ここを通るので、実行中の断り・選択のリセット・自動保存・配信はどの経路でも同じに効く。
        実体は verb のモジュールの入口(`duocad/entry.py`)。引数の検査はしない(必須は口ごとに違う。
        `catalog.Command.input_schema` / `ws_schema`)ので、呼ぶ側が済ませて来る。
        """
        function = entry_for(verb)
        self._require_open()
        if self._document_locked():
            raise DocumentBusy(
                f"形状最適化の実行中は文書を変えられない({verb})。終わるか中断してから操作すること"
            )
        staged = self._staged_shapes()
        redo_before = self.document.log.redo_count
        started = time.perf_counter()
        try:
            extra = function(self.document, **(args or {}))
        except BaseException as error:
            if self._suppress_events == 0:  # プレビューの中の確定は `preview` が1回だけ残す
                failure_log.record(self.failures_dir, phase="apply", verb=verb, args=args, document=self.document, error=error)
            raise
        # プレビューが先に計算した結果を確定が使い回すので、ここは再生の費用より小さく出る(足りない分は、次に開いたときの再生で測り直される)。
        self._build_seconds += time.perf_counter() - started
        return self._after_logged_verb(extra, staged, redo_before)

    def _after_logged_verb(self, extra: Optional[dict] = None, staged: Optional[dict] = None, redo_before: int = 0) -> dict:
        """直前にログへ積まれたverbについて変更イベントを発火する。`staged` / `redo_before` は適用の前に控えた値
        (`_staged_shapes` / やり直せる件数)。無ければ、構えた引数の参照も捨てたやり直しも数えない。"""
        operation = self.document.log.entries[-1]
        self._applied_count += 1
        self._reset_selection_if_needed(operation.verb)
        dropped = self._settle_workspace(operation.verb, extra, staged)
        payload: dict[str, Any] = {"verb": operation.verb, "seq": operation.seq, **_dropped_args(dropped)}
        discarded = redo_before - self.document.log.redo_count
        if discarded > 0:
            payload["discarded_redo"] = discarded
        if extra:
            payload.update(extra)
            # 入口が返す `warning`(断らずに確定した注意。`thread` の隙間が推奨の外など)を警告のトーストへ。
            # プレビュー(`preview` はイベントを止めて同じ口を通る)のたびには積まない
            if extra.get("warning") and self._suppress_events == 0:
                self.warnings.append(str(extra["warning"]))
        return self._emit(payload)

    def preview_envelope_regions(self, radius: float = 0.0, offset: float = 0.0) -> dict:
        """`envelope_regions` の確定前の姿。文書を変えない。分裂しても失敗にせず、全部の面の境界と面の数(`pieces`)を返す
        (確定時はトースト、プレビューは線の色で見せる。本人決定)。消えたときは `pieces=0`。
        """
        refs = selected_regions(self.document)
        sketch_id, envelope = envelope_pieces(self.document, refs, float(radius), float(offset))
        entities = [
            {"kind": entity["kind"], "params": dict(entity["params"])}
            for piece in envelope.pieces
            for entity in envelope_boundary_entities(self.document, sketch_id, piece, envelope.fitted_centers)
        ]
        return {"sketch_ghost": {"sketch_id": sketch_id, "entities": entities, "pieces": len(envelope.pieces)}}

    def preview_project_to_sketch(self, sketch_id: str) -> dict:
        """`project_to_sketch` の確定前の姿(写る図形)。文書を変えない。"""
        entities = projected_entities(self.document, sketch_id, selected_targets(self.document))
        return _projection_ghost(sketch_id, entities)

    def preview_project_outline(self, sketch_id: str) -> dict:
        """`project_outline` の確定前の姿(写る影の境界)。文書を変えない。"""
        entities = outline_entities(self.document, sketch_id, selected_bodies(self.document))
        return _projection_ghost(sketch_id, entities)

    def preview_mirror_sketch_entities(self, axis: Any) -> dict:
        """`mirror_sketch_entities` の確定前の姿(足される複製)。文書を変えない。

        対象は法線方向にずれた平行なスケッチにもまたがるので、複製ごとに足される先の `sketch_id` を添える
        (画面はその平面へ描く。`web/src/sketchLayer.ts` の `showSketchGhosts`)。
        """
        planned = mirrored_entities(self.document, selection.require_sketch_entities(self.document), axis)
        entities = [
            {"kind": kind, "params": dict(values), "sketch_id": sketch_id} for sketch_id, kind, values in planned
        ]
        return {"sketch_ghost": {"sketch_id": planned[0][0], "entities": entities, "pieces": 1}}
    # ---------------------------------------------------------------- 形状最適化を走らせる(`duocad/optimize_run.py` への委譲)
    def optimize_conditions(self) -> dict:
        """4条件がそろって走らせられるか(`optimize_run.conditions_report`)。"""
        return optimize_run.conditions_report(self.document)

    def optimize_resolution(self, rmin_mm: Any = None, element_size_mm: Any = None) -> dict:
        """要素サイズの上限・下限・既定。`element_size_mm` を渡すとその値の段も返す(`resolution_limits`)。
        `rmin_mm`(密度フィルタ半径)は扱えない(二値探索に密度フィルタが無い)ので、届いたら `OptimizeInputError`
        (`net/ws.py` の `optimize_resolution` が `ValueError` として拾い、`{"error": ...}` の非トースト表示へ運ぶ)。
        """
        if rmin_mm is not None:
            raise optimize_run.OptimizeInputError(
                "rmin_mm(最小部材幅/密度フィルタ半径)はこの版では扱えない。"
                "二値探索は密度フィルタを持たないので、要素サイズを直接指定すること"
            )
        return optimize_run.resolution_limits(self.document, element_size_mm)

    def cancel_optimization(self) -> dict:
        """走っている最適化に降りるよう伝える(旗を立てるだけ。実際に降りるのは次に進捗が出た時点)。
        旗は実行ごとに持つ。実行前の要求は次の実行へ持ち越さない。
        """
        run = self.optimization.active
        if run is not None:
            run.cancel()
        return {"cancelled": True}

    def request_finish(self, step: Optional[int] = None) -> dict:
        """走っている探索に仕上げを頼み、受付が閉じていれば False を返す。"""
        run = self.optimization.active
        return {"finishing": run is not None and run.request_finish(step)}

    def mark_finishing(self, step: int) -> None:
        """実行後の仕上げを始め、探索への仕上げ要求の受付を閉じる。"""
        self.optimization.mark_finishing(step)

    def steps_for_current(self) -> Any:
        """いま開いている文書の直近の実行のステップ(無ければ None)。同じオブジェクトか同じファイル名で判定する
        (`_document_locked` と同じ理由)。"""
        return self.optimization.steps_for(self.document, self._current_name)

    def steps_have_finisher(self) -> bool:
        """いま開いている文書のステップに仕上げ手段があるか。"""
        return self.optimization.has_finisher(self.document, self._current_name)

    def steps_finishable(self) -> bool:
        """直近の実行と同じ前提でステップを仕上げられるか。"""
        return self.optimization.finishable(self.document, self._current_name)

    @property
    def optimizing(self) -> bool:
        """形状最適化が走っているか(`begin_optimization` 〜 `end_optimization`)。どの文書でかは問わない(同時に走るのは1本だけ。docs/TOPOPT.md)。"""
        return self.optimization.active is not None

    @property
    def optimizing_name(self) -> Optional[str]:
        """走らせている文書のファイル名(走っていない・無題なら None)。"""
        run = self.optimization.active
        return run.name if run is not None else None

    @property
    def optimization_visible(self) -> bool:
        """**いま開いている文書が**最適化を走らせている文書か。進捗・中断・実行中の表示はこれが真のときだけ出す。"""
        return self._document_locked()

    def _document_locked(self) -> bool:
        """今の文書が、走っている最適化の対象か(=文書を変える操作を断るか)。同じオブジェクトか同じファイル名で判定する
        (実行中に同じファイルを開き直すとディスクから再生した別の `Document` になり、名前で見ないと編集できて結果がその編集を上書きする)。
        """
        return self.optimization.visible(self.document, self._current_name)

    def optimization_status(self) -> dict:
        """開いている文書の実行と、中断・仕上げ要求の状態。"""
        run = self.optimization.active
        return run.status() if self.optimization_visible else {"running": False}

    def begin_optimization(self) -> None:
        """イベントループ上で開始元を固定し、深い作業コピーと新しい要求受付を作る。"""
        self.optimization.begin(self.document, self._current_name, self._created)

    def end_optimization(self) -> None:
        """実行の文書ロックを解き、要求受付と作業コピーを手放す。"""
        self.optimization.end()

    def deliver_optimization_result(self, result: dict) -> dict:
        """足し終えた結果を、走らせた文書のファイルへ届ける。`end_optimization` より前に、イベントループのスレッドで呼ぶ
        (ワーカースレッドで文書を差し替えると、同時に届いた「開く」と入れ違う)。

        結果は実行が読んでいた文書の写しに足されている(`optimize_run.run`)ので、まず走らせた文書へ移す。届け先は3通り:

        - その文書を開いたまま … 変更イベントを発火し、自動保存する。
        - 同じファイルを開き直していた … 開き直した写し(編集を断られていたので捨てて失うものは無い)を実行の文書へ差し替える。
        - 別の文書を開いている … 実行の文書をそのファイルへ書くだけ。戻り値に `"elsewhere": True` を付け、画面へは配らず
          次に開いたときに見せる(`net/ws.py`)。

        結果の警告(`warning`)を `Session.warnings` へ積むのは、その文書を開いているときだけ。離れている間の分は結果の
        `warning` に載せ、戻ってきたときにパネルの通知で読ませる(`net/ws.py`)。`state != "done"` のときは警告の行き先を決めるだけ。
        """
        run = self.optimization.active
        if run is not None:
            run.adopt_results()
        document = run.document if run is not None else None
        name = run.name if run is not None else None
        here = run is None or run.matches(self.document, self._current_name)
        if here and result.get("warning"):
            self.warnings.append(result["warning"])
        if result.get("state") != "done":
            return result if here else dict(result, elsewhere=True)
        if here:
            if document is not None and self.document is not document:
                self._replace_document(document, current_name=name, created=run.created)
            applied = None
            if "body_id" in result:
                applied = self._after_logged_verb(
                    {
                        "body_id": result["body_id"],
                        "name": result["name"],
                        "triangle_count": result["triangle_count"],
                    }
                )
            # 配る前にディスクへ書く(2026-09-13実測: 数時間がかりの実行が、結果を見る前にサーバプロセスごと消えた)。
            # 変更イベントを発火しない経路(結果にボディが無い)でも書く。
            self.autosave()
            return result if applied is None else dict(result, applied=applied)
        return self.optimization_results.deliver_elsewhere(run, result)

    def run_optimization(
        self,
        *,
        target_safety_factor: Any = optimize_run.DEFAULT_TARGET_SAFETY_FACTOR,
        element_size_mm: Any = None,
        min_width_mm: Any = None,
        max_evaluations: Any = None,
        progress: Any = None,
        debug: Any = None,
        debug_kinds: Any = None,
        rmin_mm: Any = None,
        max_iter: Any = None,
        material_min_mm3: Any = None,
        material_max_mm3: Any = None,
    ) -> dict:
        """形状最適化を端から端まで走らせ、結果をメッシュボディとして足す。

        重い(数十秒〜数分)ので、呼び出し側は別スレッド(`asyncio.to_thread`)で回す。`progress(event: dict)` はそのスレッドから呼ばれる。
        `debug` / `debug_kinds` は開発用の可視化(`?debug=space` / `?debug=anchors` / `?voxel=1`)の材料を `optimize_run.run()` へ
        渡す口で、頼まなければ費用ゼロ・結果にも文書にも影響しない。
        `rmin_mm` / `max_iter` / `material_min_mm3` / `material_max_mm3` は旧SIMP方式の引数で扱えない。キーワードとして受け続けるのは、
        届いたときに `TypeError` でなく `OptimizeInputError`(意味を説明した文)で断るため(`net/ws.py` が転送すればここ1か所で断る)。
        `state != "done"` のときは文書を変えていない。

        呼び出し側が `begin_optimization` を済ませていなければ、ここで開始・届け・終了まで囲む(テスト・スクリプトの直呼び。
        戻り値は成功時に `"applied"` 付き)。`net/ws.py` は別スレッドへ投げる前に開始しておき(issue #35)、届け
        (`deliver_optimization_result`)はイベントループへ戻ってから自分で呼ぶ(ここは結果を実行の文書へ足すところまで)。
        """
        unsupported = {
            "rmin_mm": rmin_mm,
            "max_iter": max_iter,
            "material_min_mm3": material_min_mm3,
            "material_max_mm3": material_max_mm3,
        }
        given = sorted(key for key, value in unsupported.items() if value is not None)
        if given:
            raise optimize_run.OptimizeInputError(
                f"{', '.join(given)} はこの版では扱えない(二値探索は密度フィルタ・SIMP反復・"
                "材料量の直接指定を持たない。目標安全率・要素サイズ・評価予算(max_evaluations)"
                "を使うこと)"
            )
        options = optimize_run.OptimizeOptions(
            target_safety_factor=float(target_safety_factor),
            element_size_mm=None if element_size_mm is None else float(element_size_mm),
            min_width_mm=None if min_width_mm is None else float(min_width_mm),
            max_evaluations=None if max_evaluations is None else int(max_evaluations),
        )
        owned = not self.optimizing
        if owned:
            self.begin_optimization()
        try:
            run = self.optimization.prepare_search()
            steps = run.start_search()
            result = optimize_run.run(
                run.work,
                options,
                progress=_tagged(progress, steps),
                should_cancel=run.cancelled,
                debug=debug,
                debug_kinds=debug_kinds,
                steps=steps,
                finish_request=run.read_finish_request,
            )
            if owned:
                result = self.deliver_optimization_result(result)
        finally:
            if owned:
                self.end_optimization()
        return result

    def finish_optimization_step(self, step: int, *, progress: Any = None, debug: Any = None,
                                 debug_kinds: Any = None) -> dict:
        """直近の実行の `step` 番目のステップを、探索をやり直さずに仕上げて結果を足す(`optimize_run.finish_step`)。

        `run_optimization` と同じく重いので別スレッドで回し、呼び出し側が `begin_optimization` を済ませていなければここで囲む。
        仕上げる先は開始時に控えた文書(いま開いている文書が直近の実行の文書であることは `net/ws.py` が確かめる)。
        その文書が実行の後で変わっていたら `OptimizeInputError` で断る(`OptimizationRecord.require_unchanged`)。
        """
        owned = not self.optimizing
        if owned:
            self.begin_optimization()
        try:
            run = self.optimization.prepare_finish()
            steps = run.record.steps if run.record is not None else None
            result = optimize_run.finish_step(run.work, steps, int(step), progress=_tagged(progress, steps),
                                              should_cancel=run.cancelled, debug=debug,
                                              debug_kinds=debug_kinds)
            if owned:
                result = self.deliver_optimization_result(result)
        finally:
            if owned:
                self.end_optimization()
        return result

    # ---------------------------------------------------------------- ファイル操作
    # 保存形式は操作ログのJSON(docs/DESIGN_DECISIONS.md「技術選定の根拠」)。保存したものが開けないなら再生が壊れているので、隠さない。
    @contextlib.contextmanager
    def background_autosave(self):
        """この中で掛けた verb の自動保存は、JSON 化までをその場で済ませ、ファイルへの書き込みを書き手スレッドへ回す。

        画面の操作(`net/ws.py` の `_apply`)だけが使う。書く回数・書く時点(配る前に中身を確定する)は変わらず、
        落ちたとき最後の変更を失いうる間(書き込みが終わるまで)も同じ長さのまま、応答から書き込みの時間だけが外れる
        (14.9 MB の文書で 22 ms。issue #173)。呼び手は配った後に `pending_write` を待って `settle_autosave()` を呼ぶ。
        無題の文書の最初の保存は名前(`current_name`)が配りものに載るので、その場で書く。
        """
        with self.autosaver.background():
            yield

    @property
    def pending_write(self) -> Optional[concurrent.futures.Future]:
        """書き手スレッドへ回して、まだ結果を読んでいない書き込み(`background_autosave`)。"""
        return self.autosaver.pending_write

    def settle_autosave(self) -> bool:
        """回した書き込みが済んでいれば結果を `saved` と警告へ写す。書けなかったときだけ False。済んでいなければ何もしない。"""
        return self.autosaver.settle()

    def save_document(self, name: Any = None, *, autosave_untitled: bool = False) -> dict:
        """操作ログをJSONで書き出す。verbではない(ログに載らない)。

        契約は2つに割れている:

        - `save_document()`(引数なし) … いま編集しているファイルへ上書きする。編集中のファイルが無ければ、無題の最初の
          自動保存が書けなかった(`saved` が False)ときだけ自動保存と同じ `untitled-<n>.json` へ書き、それ以外は拒否する
          (Ctrl+S は「未保存」の札が勧める書き直しの口)。
        - `save_document(name)` … 新しい名前でのみ保存する。既に在る名前は拒否する(いま編集しているファイルの名前でも)。

        `name == self._current_name` なら通す、という例外条項を置かない(本人決定)。例外を残すと、後から別のUIを足したときに
        そこだけ穴が開き、しかもその穴は誰にも見えない。塞いでいるのは「編集中でないファイルを上書きできる」穴で、誤クリック1回で
        無関係なモデルが今の文書に置き換わり、操作ログが唯一の正である以上、失ったものは復旧できない。
        拒否の文はどうすればできるかまで言う(封筒 `net/ws.py` の `{"type":"error"}` が `{型名}: {文}` を前置するので、文だけで人に通じる形で)。

        `name` はファイル名だけ(`DocumentStore.resolve_document_name` が区切り文字・絶対パス・`..` を拒否する)。
        その検査を先に通す(models/ の外を指す名前は、存在の有無を問う前に断る)。
        呼び手は自動保存が主(issue #5、2026-09-16): 文書が変わるたび `autosave()` が引数なしで呼び、無題なら
        `untitled-<n>.json` を `name` に渡す(`autosave_untitled`)。人が名前を決める口は `rename_document`。
        `autosave_untitled` は最適化の実行中の別名保存の拒否を外す: 拒否が守るのは「実行の対象の写しを別名で編集できる
        文書にしない」ことで、無題の文書自身を初めて書く自動保存(結果の届け)はそれに当たらない。
        """
        self.autosaver.drain()
        self.autosaver.supersede()
        if name is None:
            if self._current_name is None and not self.saved:
                return self.save_document(self.store.unused_untitled_name(), autosave_untitled=True)
            if self._current_name is None:
                raise ValueError(
                    "編集中のファイルが無い"
                    "(ファイルパネルで名前を付けて保存すれば、以後はそこへ上書きできる)"
                )
            target = self.store.resolve_writable_name(self._current_name)
        else:
            target = self.store.resolve_writable_name(name)
            self._require_open()  # 閉じている間の空の文書を、新しい名前のファイルにしない
            if target.exists():
                # どちらの枝も拒否する(分かれるのは「次に何をすればよいか」の文言だけ)。
                raise ValueError(
                    f"{target.name} は既にある(いま編集中のファイルで、自動保存とCtrl+Sが書いている)"
                    if target.name == self._current_name
                    else f"{target.name} は編集中ではない(先に開けば上書きできる)"
                )
        if name is not None and not autosave_untitled and self._document_locked():
            # 名前を変えて書くと、編集を断っている写しが別名で編集できる文書になり、結果は
            # 元の名前へ届く(写しには入らない)。
            raise ValueError(
                f"形状最適化の実行中は別名で保存できない({self.optimizing_name or '無題の文書'} の実行が終わるか中断してから)"
            )
        created = self._created if name is None else time.time()
        payload = self.document.log.to_file_chunks(created=created)
        snapshot = self._capture_snapshot()
        with self.autosaver.locked():
            self.store.write_document_file(target, payload)
            if snapshot is not None:
                self.store.write_snapshot(target, snapshot)
            if name is not None:
                # 同じ名前の古い文書(外で消された)の絵が残っていれば、それはこの文書の絵ではない。
                self.store.drop_thumbnail(target)
            # 書けてから現在ファイルにする。先に控えると、書き込みが落ちたとき「存在しないファイルを編集中」になり、
            # 次の引数なし保存が黙って新しいファイルを作る。
            self._current_name = target.name
            self._created = created
            self.autosaver.mark_saved()
            self.optimization.named(self.document, target.name)
        return {
            "action": "save",
            "path": str(target),
            "name": target.name,
        }

    @property
    def saved(self) -> bool:
        """今の文書がそのままファイルに載っているか(`state()["saved"]`)。自動保存が書けなかったときだけ False
        (無題で何も変えていない文書は True)。
        """
        return self.autosaver.saved

    def autosave(self) -> bool:
        """今の文書をディスクへ書く(1操作ごとの自動保存。issue #5、本人判断 2026-09-16)。

        `_emit` が verb の応答のたびに呼ぶ(undo / redo も含む。ファイルは常に今の文書の鏡)。無題の文書は最初の変更で
        `untitled-<n>.json` を自動で付ける(人が名前を決めるのは `rename_document`)。
        失敗しても例外にしない(文書の変更は確定済みで巻き戻せない)。書けなかったことは警告と `saved=False` で知らせ、
        戻り値は書けたか。捕まえるのは種類を問わない: Windows では別のプログラムがファイルを開いているだけで
        `os.replace` が `PermissionError` になり(実測)、漏れると最適化の経路で結果も終了の `optimize_status` も配られず画面が実行中のまま固まる。
        費用は操作ログ全体のJSON化と書き込み。大きな操作の JSON は `OpLog` が覚えていて(`to_file_chunks`)、14.9 MB の文書で
        JSON 化 4 ms・書き込み 22 ms(実測)。画面の操作では書き込みを書き手スレッドへ回す(`background_autosave`)。
        debounce は入れない(落ちたとき最後の変更が残る保証が崩れる。issue #5 の本人決定)。
        """
        try:
            if self._current_name is None:
                self.save_document(self.store.unused_untitled_name(), autosave_untitled=True)
            elif self.autosaver.background_active:
                self.autosaver.save_current(self._current_name, self.document.log, self._created, self._capture_snapshot())
            else:
                self.save_document()
        except Exception as error:  # noqa: BLE001 - 書けない理由は何であれ画面へ出す
            return self.autosaver.failed(error)
        return True

    def rename_document(self, name: Any, source: Any = None) -> dict:
        """`source`(省くと、いま編集している文書)の名前を変える(ディスク上で移す)。verbではない。
        人が名前を付ける口(ファイル一覧のカードのタイトル。issue #5)。`name` が既に在れば拒否(上書きの口は持たない。`copy_document` と同じ)。
        無題で何も変えていない文書(ファイルがまだ無い)は、その名前で空の文書を書く。
        """
        # `resolve()` は既にあるファイルの綴りに直すので、打った綴りで組み直す(大文字小文字だけの改名を残すため)。
        target = self.store.resolve_writable_name(name)
        target = target.with_name(str(name))
        if source is not None:
            origin = self.store.resolve_document_name(source)
            if origin.name != self._current_name:
                return self._rename_other(origin, target)
        # 閉じている間に通すと、空の文書がその名前で書かれる(トップ画面のまま新規ファイルが増える)。
        self._require_open()
        if self._document_locked():
            # 移すと、終わった結果が元の名前で新しいファイルとして書かれる。
            raise ValueError(
                f"形状最適化の実行中は名前を変えられない({self.optimizing_name or '無題の文書'} の実行が終わるか中断してから)"
            )
        self._refuse_taken_name(self._current_name, target)
        if self._current_name is None:
            return dict(self.save_document(target.name), action="rename", previous=None)
        self.autosaver.drain()
        with self.autosaver.locked():
            previous = self._current_name
            source = self.store.resolve_document_name(previous)
            stale = source.exists() and not self.autosaver.saved
            self.store.rename_document_file(source, target, self.document.log, self._created)
            self._current_name = target.name
            self.autosaver.mark_saved()
            if stale:
                # 直前の自動保存が書けなかったので、移したファイルは最後の変更を持っていない。文書を書き直す。
                # 書けなければ未保存のまま残す(`autosave` と同じく、例外にせず警告と `saved=False` で知らせる)。
                try:
                    self.store.write_document_file(target, self.document.log.to_file_chunks(created=self._created))
                except Exception as error:  # noqa: BLE001
                    self.autosaver.failed(error)
        return self._renamed(previous, target)

    def _rename_other(self, origin: Path, target: Path) -> dict:
        """開いていない文書の改名。ファイルと付随物を移すだけで、いま編集している文書には触れない(トップ画面からも通る)。"""
        if self.optimizing and origin.name == self.optimizing_name:
            # 移すと、終わった結果が元の名前で新しいファイルとして書かれる。
            raise ValueError(f"{origin.name} は形状最適化の実行中(終わるか、開いて中断してから名前を変える)")
        self._refuse_taken_name(origin.name, target)
        self.autosaver.drain()  # 書きかけの書き込みが、移した後のファイルを元の名前で書き戻さないように
        with self.autosaver.locked():
            self.store.rename_document_file(origin, target)
        return self._renamed(origin.name, target)

    def _refuse_taken_name(self, previous: Optional[str], target: Path) -> None:
        """`previous` の改名先が、別の文書のものなら断る。ファイルが無くても、これから書かれる名前は使えない
        (外で消された編集中の文書・実行中の最適化の結果・書けずに控えた結果。移したファイルを後から上書きする)。
        """
        if target.exists() and not self.store.is_respelling(previous, target):
            raise ValueError(f"{target.name} は既にある(別の名前にする)")
        reserved = [self._current_name, *self.optimization_results.undelivered_names()]
        if self.optimizing:
            reserved.append(self.optimizing_name)
        wanted = os.path.normcase(target.name)
        if any(name is not None and name != previous and os.path.normcase(name) == wanted for name in reserved):
            raise ValueError(f"{target.name} は別の文書がこれから書く名前(別の名前にする)")

    def _renamed(self, previous: str, target: Path) -> dict:
        """改名を、名前で引く控え(最適化の記録・書けなかった結果・まだ見せていない通知)へ写し、応答を組む。"""
        self.optimization.renamed(previous, target.name)
        self.optimization_results.renamed(previous, target.name)
        return {"action": "rename", "path": str(target), "name": target.name, "previous": previous}

    def open_document(self, name: Any) -> dict:
        """保存した操作ログを読み、再生して文書を差し替える(§3.1「これが正」)。`name` はファイル名だけ(`save_document` と同じ)。

        失敗しても今の文書を壊さない(新しい `Document` で再生し切ってから差し替える)。
        形状最適化の実行中も断らない(`new_document` も同じ)。実行は開始時の文書を持ったまま走り、結果はそのファイルへ届く
        (`deliver_optimization_result`)。走らせているファイル自身を開き直した写しは、終わるまで編集を断る(`_document_locked`)。
        差し替えの後始末は `_replace_document`(`new_document` と共通)。
        """
        source = self.store.resolve_document_name(name)
        self._save_before_leaving()  # 同じ名前を開き直すとき、書きかけの最後の変更を読み落とさないためにも要る
        kept = self.optimization_results.take_document(source.name)
        if kept is not None:
            return self._open_undelivered(source.name, kept)
        if self.prebuilder is not None:
            self.prebuilder.wait_for(source.name)
        payload, digest = self.store.read_document_file_with_digest(source)
        log = OpLog.from_payload(payload)
        restored = self.store.read_snapshot(source, digest, len(log.entries))
        document = None
        if restored is not None:
            try:
                document = self._document_from_snapshot(log, restored)
                build_seconds = restored.build_seconds
            except Exception:  # noqa: BLE001 - 読めたのに組み立てられないスナップショットは捨てて、再生で開く
                self.store.drop_snapshot(source)
                self.store.snapshot_failures += 1
                restored = None
        if document is None:
            document = Document()
            document.log = log
            started = time.perf_counter()
            log.replay(document)
            build_seconds = time.perf_counter() - started
        note_ids_in_use(document)

        # 開けたものが編集中のファイルになる。再生が落ちたときはここまで来ないので現在名も差し替わらない。
        self._replace_document(
            document, current_name=source.name, created=OpLog.created_of(payload)
        )
        self._build_seconds = build_seconds
        self._opened_digest = digest
        if restored is not None:
            self._register_history_hydrator(document, len(log.entries))
            try:
                for faces, blob in self.view.adopt_warm(restored.warm):  # 開いた直後の配信が、境界箱・体積・三角形を測り直さない
                    self._snapshot_memo.seed_faces(faces, blob)
                self.view.adopt_warm_sketches(restored.warm_sketches)  # スケッチの領域も
                for obj, data in restored.seeds:
                    self._snapshot_memo.seed(obj, data)
            except Exception:  # noqa: BLE001 - 控えは派生物。戻せなかった分は開いた後に測る(戻せた分は、それぞれ文書の形に結んである)
                self.store.snapshot_failures += 1
            self._warm_seconds = restored.warm_seconds
            self._warm_written = restored.warm_richness
        elif build_seconds >= document_snapshot.MIN_BUILD_SECONDS:
            self._write_snapshot_after_replay(source, digest)
        return self._emit({
            "change": "document",
            "action": "open",
            "path": str(source),
            "name": source.name,
        })

    def _document_from_snapshot(self, log: OpLog, restored: "document_snapshot.Restored") -> Document:
        """再生せずに、スナップショットの写しから文書を組み立てる(`open_document`)。選択・表示は再生した文書と同じ初期値。"""
        document = Document()
        document.log = log
        document.bodies.extend(restored.bodies)
        document.sketches.extend(restored.sketches)
        vars(document.optimize).update(restored.optimize)
        for kind, number in restored.numbering.items():
            log.note_number(kind, number)
        return document

    def _register_history_hydrator(self, document: Document, floor: int) -> None:
        """再生せずに開いた文書の undo 用の「操作前の形」(`verbs/_common.SNAPSHOTS`)を、最初に要った時点で作る。

        `floor` までの操作が開く前の履歴で、それより後はこの文書で掛けた操作(自分の表を持っている)。
        ログの先頭から `floor` までを新しい文書へ再生し、できた表のうち、まだ無い鍵だけを今の文書へ足す
        (今の文書の表が新しい)。再生と同じ費用が、その最初の1回の undo にだけ掛かる。
        """
        log = document.log

        def hydrate(target: Document) -> None:
            fresh = Document()
            fresh.log = log
            for operation in log.entries:
                if operation.seq > floor:
                    break
                verb_handler(operation.verb).do(fresh, operation)
            mine = SNAPSHOTS.setdefault(target, {})
            for key, value in SNAPSHOTS.get(fresh, {}).items():
                mine.setdefault(key, value)

        HYDRATORS[document] = hydrate

    def snapshot_cost(self) -> float:
        """今の文書を開き直さずに済ませる値打ち[秒]: 再生にかかった時間 + 境界箱・体積・三角形分割を測った時間。"""
        return self._build_seconds + self._warm_seconds + self.view.measured_seconds

    def _capture_snapshot(self, *, only_if_richer: bool = False) -> Optional["document_snapshot.Captured"]:
        """自動保存と一緒に預ける再生結果と測った控えの写し(値打ちのある文書だけ。無ければ None)。写せなくても保存は成功のまま。
        `only_if_richer` は、いま載っているより控えが増えていないとき None(文書を離れるとき。`_write_warm_snapshot`)。"""
        if not self._open or self.snapshot_cost() < document_snapshot.MIN_BUILD_SECONDS:
            return None
        try:
            captured = document_snapshot.capture(
                self.document,
                memo=self._snapshot_memo,
                build_seconds=self._build_seconds,
                warm=self.view.export_warm(),
                warm_sketches=self.view.export_warm_sketches(),
                warm_seconds=self._warm_seconds + self.view.measured_seconds,
            )
        except Exception:  # noqa: BLE001 - 派生物。写せない文書は次も再生で開く
            self.store.snapshot_failures += 1
            return None
        richness = captured.header["warm"]["richness"]
        if only_if_richer and richness <= self._warm_written:
            return None
        self._warm_written = richness
        return captured

    def _write_warm_snapshot(self, *, only_if_richer: bool, file_sha256: Optional[str] = None) -> bool:
        """開いている文書の再生結果と測った控えを、スナップショットへ預け直す。ファイルが今の文書と同じと分かっているとき
        (書き込み待ちが無く `saved`)だけ書く。文書を離れるとき(`_save_before_leaving`)と先読みの子(`prepare_warm`)が呼ぶ。
        鍵 `file_sha256` を省くと、このプロセスが最後に読んだ・書いたファイルの鍵(`DocumentStore.known_digest`)を使う。
        ファイルがそれから外で書き換えられていれば書かない(開いていた文書の状態を、別の中身のファイルの鍵に結ばない)。"""
        if self._current_name is None or not self.saved or self.optimizing:
            return False
        path = self.store.resolve_document_name(self._current_name)
        with self.autosaver.locked():
            file_sha256 = file_sha256 or self.store.known_digest(path)
        if file_sha256 is None:
            return False
        captured = self._capture_snapshot(only_if_richer=only_if_richer)
        if captured is None:
            return False
        with self.autosaver.locked():
            if self.store.known_digest(path) != file_sha256:
                return False  # 写しを作っている間にファイルが替わった
            return self.store.write_snapshot(path, captured, file_sha256=file_sha256)

    def prepare_warm(self) -> str:
        """画面が最初に受け取るもの(`state_meta` と `delta`)を今のうちに測り、測った控えをスナップショットへ預ける(先読みの子が、
        開いたばかりの文書に対して呼ぶ。配るものは捨てる)。再生も測定も速かった文書には「速い」の印を預ける。戻り値は預けた状態
        (`document_snapshot.header_status` と同じ語)。"""
        digest = self._opened_digest
        path = self.store.resolve_document_name(self._current_name)
        self.state_meta()
        self.delta({})
        self.take_warnings()
        if digest is None:
            return "missing"
        if self.snapshot_cost() < document_snapshot.MIN_BUILD_SECONDS:
            self.store.write_snapshot(path, document_snapshot.light_marker(), file_sha256=digest)
            return "light"
        self._write_warm_snapshot(only_if_richer=False, file_sha256=digest)
        return self.store.snapshot_status(path, digest)

    def _write_snapshot_after_replay(self, source: Path, file_sha256: str) -> None:
        """再生で開いた文書(開いた時点の状態はファイルと同じ)の再生結果を預ける。次に開くときは再生しない。"""
        captured = self._capture_snapshot()
        if captured is None:
            return
        with self.autosaver.locked():
            self.store.write_snapshot(source, captured, file_sha256=file_sha256)

    def _open_undelivered(self, name: str, kept: tuple[Document, Optional[float]]) -> dict:
        """ファイルへ書けなかった最適化の結果入りの文書を開き、もう一度書く。開いた時点で今の文書になるので手放す。"""
        document, created = kept
        self._replace_document(document, current_name=name, created=created)
        self.autosave()
        return self._emit({
            "change": "document",
            "action": "open",
            "path": str(self.store.resolve_document_name(name)),
            "name": name,
        })

    def new_document(self) -> dict:
        """空の文書へ差し替える(「新規」)。verbではない(ログに載らない)。

        今の文書は捨てられ、undoでは戻らない(`open_document` と同じ)。確認は挟まない(一覧からのクリック1つで別の文書へ移れるのに、
        空の文書へ移るときだけ確認すると挙動が割れる。`web/src/FilesPanel.svelte`)。自動保存が書けていなかったときだけ、
        捨てる前に書き直す(`_save_before_leaving`)。
        編集中のファイルも無くなる(`current_name=None`)。次に文書を変えた瞬間に自動保存が `untitled-<n>.json` を作る
        (それまで引数なしの `save_document()` は拒否される)。
        """
        self._save_before_leaving()
        self._replace_document(Document(), current_name=None, created=None)
        return self._emit({
            "change": "document",
            "action": "new",
            # 開いたファイルが無いので `path` / `name` は `None`(`web/src/App.svelte` はこれで表示を(無題)・保存状態を「未保存」へ戻す)。
            "path": None,
            "name": None,
        })

    def close_document(self) -> dict:
        """文書を閉じてトップ画面(何も開いていない状態)へ戻す。verbではない。自動保存が書けていなかったときだけ書き直す。
        空の `Document` に差し替えてundoの山ごと捨てる: 中身を残したまま閉じた扱いにすると、開き直さずに編集できる経路が
        1つでも残った瞬間に、前の文書の続きが `untitled-<n>.json` として書かれる。
        """
        self._save_before_leaving()
        return self._close_without_saving()

    def _close_without_saving(self) -> dict:
        self._replace_document(Document(), current_name=None, created=None)
        self._open = False
        return self._emit({
            "change": "document",
            "action": "close",
            "path": None,
            "name": None,
        })

    def _save_before_leaving(self) -> None:
        """自動保存が書けていない文書を手放す前に、もう一度書く。それも書けなければ ValueError で切り替えを止める
        (本人判断 2026-11-05、issue #279。確認ダイアログは挟まず、書けた文書は今どおり黙って切り替える)。
        """
        self.autosaver.drain()
        if not self._open:
            return
        if self.saved:
            self._write_warm_snapshot(only_if_richer=True)  # 開いた後に測った控えを預ける。次に開くとき測り直さない
            return
        # `autosave()` は画面の操作では書き手スレッドへ回すので、書けたかをここで知れない。同期で書く。
        try:
            self.save_document()
        except Exception as error:  # noqa: BLE001 - 書けない理由は何であれ切り替えを止めて画面へ出す
            self.autosaver.failed(error)
            raise ValueError(
                f"今の文書の未保存の変更をファイルへ書けないので、切り替えなかった({type(error).__name__}: {error})。"
                "ファイルを掴んでいるプログラムを閉じてから、もう一度押す"
            ) from error

    def _replace_document(
        self, document: Document, *, current_name: Optional[str], created: Optional[float]
    ) -> None:
        """今の文書を `document` へ差し替える(`open_document` / `new_document` の共通部分)。

        `current_name` は既定値を持たない(キーワード必須): 既定で持ち越すと、`new_document` の後に前の文書のファイル名が残り、
        引数なしの `save_document()` が捨てたはずのファイルを空の文書で潰す。
        配りものは `view.reset()` で作り直す(Bodyのidは再生で作り直されるが同じidが再び現れうる。古い形状を指したキャッシュが
        残ると別の文書の形を配る)。選択集合は `Document` が持つので、差し替えた時点で空になっている。
        """
        self.autosaver.drain()  # 回した書き込みは前の文書のもの。書き終えてから差し替える(結果の `saved` を新しい文書へ持ち越さない)
        self.document = document
        self._open = True  # 閉じる側(`close_document`)は差し替えの後で False に戻す
        self._current_name = current_name
        self._created = created
        self.autosaver.mark_saved()  # 開いた/空にした文書に、書けなかった変更は無い
        self._build_seconds = 0.0  # 開く側(`open_document`)が、再生にかかった時間で上書きする
        self._warm_seconds = 0.0
        self._warm_written = 0
        self._opened_digest = None
        self._snapshot_memo = document_snapshot.Memo()
        # キャッシュの破棄は `view` の1呼び出し(とくに版の数え上げを消さない理由は `DocumentView.reset` の docstring)。
        self.view.reset(document)
        self._applied_count += 1
        self._generation += 1
        self.workspace.reset()

    def list_documents(self) -> dict:
        self.store.ensure_models_dir()
        self.autosaver.drain()
        return self.store.list_documents(read_lock=self.autosaver.locked())

    def copy_document(self, source: Any, dest: Any) -> dict:
        origin = self.store.resolve_document_name(source)
        target = self.store.resolve_writable_name(dest)
        self.autosaver.drain()  # 書きかけの最後の変更の無いファイルを写さない
        return self.store.copy_document_file(origin, target)

    def delete_document(self, name: Any) -> dict:
        """`models_dir` の `name` を一覧から外してゴミ箱へ移す(`DocumentStore.trash_document_file`)。verbではない。
        いま編集しているファイルなら、移してから文書を閉じる(応答に `closed: True`)。閉じずに残すと、次の操作の自動保存が
        削除したはずの中身を `untitled-<n>.json` として黙って復活させる。ファイルを移せなかったら閉じない。
        自動保存が書けていない文書は、移す前に書き直す(書けなければ削除しない。ゴミ箱に古い中身だけが残らないように)。
        無ければ FileNotFoundError。確認は挟まない(画面側が行内で聞く。`FilesPanel.svelte`)。
        応答の `path` は移した先。サムネイルとスナップショットは作り直せるので消す。
        """
        target = self.store.resolve_document_name(name)
        if self.optimizing and target.name == self.optimizing_name:
            # 移しても、終わった結果が同じ名前で書き戻されて黙って復活する。
            raise ValueError(
                f"{target.name} は形状最適化の実行中(終わるか、開いて中断してから削除する)"
            )
        self.autosaver.drain()  # 書きかけの書き込みが、移した後のファイルを書き戻さないように
        if target.name == self._current_name and not self.saved:
            self._save_before_leaving()
        with self.autosaver.locked():
            moved = self.store.trash_document_file(target)
        # 書けなかった結果も一緒に捨てる(残すと、同じ名前で作り直したファイルを開いたときに出てくる)。
        self.optimization_results.discard(target.name)
        self.store.drop_thumbnail(target)
        self.store.drop_snapshot(target)
        deleted = {"action": "delete", "path": str(moved), "name": target.name}
        if target.name == self._current_name:
            # 書き直さずに閉じる(移した後に `_save_before_leaving` を通すと、`models/` に作り直しうる)。
            self._close_without_saving()
            deleted["closed"] = True
        return deleted

    def save_thumbnail(self, name: Any, png: Any) -> dict:
        return self.store.save_thumbnail(name, png)

    def get_thumbnail(self, name: Any) -> dict:
        return self.store.get_thumbnail(name)

    def export_step_file(self, path: Any) -> dict:
        """STEPを書き出す。ログに載らない。対象はいま表示中のBodyだけ。非表示で除外した件数は `skipped_hidden` として必ず応答に載る。"""
        target = self.store.resolve_export_path(path, _STEP_SUFFIXES)
        return {"action": "export_step", **io_step.export(self.document, target, "step")}

    def export_stl_file(self, path: Any) -> dict:
        """STLを書き出す。粗さは `io_step.STL_DEVIATION` 固定で、人にもAIにも選ばせない。
        対象はいま表示中のBodyだけ。非表示で除外した件数は `skipped_hidden` として必ず応答に載る。応答の `deviation` は書いた粗さの記録で入力ではない。
        """
        exported = io_step.export(self.document, self.store.resolve_export_path(path, _STL_SUFFIXES), "stl")
        return {
            "action": "export_stl",
            "path": exported["path"],
            "deviation": io_step.STL_DEVIATION,
            "body_ids": exported["body_ids"],
            "skipped_hidden": exported["skipped_hidden"],
            "overwrote": exported["overwrote"],
        }

    def take_warnings(self) -> list[str]:
        """溜まった警告を取り出して空にする。リストを束ね直さず中身を空にする: `DocumentView` が同じリストオブジェクトへ積むので、
        別のリストへ差し替えると以後 `view` が積んだ警告が誰にも読まれず消える。
        """
        warnings = list(self.warnings)
        self.warnings.clear()
        return warnings


def _verb_method(verb: str, function: Any) -> Any:
    """`session.fillet(2.0)` の形で verb を呼べるメソッド。中身は `Session.apply` だけ。
    位置引数・既定値は入口(`duocad/entry.py`)の引数の並びに従う(Pythonから組み立てる側のため。WebSocket と MCP は `apply` を直接呼ぶ)。
    """
    signature = inspect.signature(function)
    #: 入口が引数をキーワード専用にしているときの、位置引数の並び(`_enter_add_rectangle`)
    positional = getattr(function, "positional", None)

    def method(self: "Session", *args: Any, **kwargs: Any) -> dict:
        if positional is not None:
            if len(args) > len(positional) or set(positional[: len(args)]) & set(kwargs):
                raise TypeError(f"{verb}: 位置引数は {positional} の順")
            args, kwargs = (), {**dict(zip(positional, args)), **kwargs}
        bound = signature.bind(self.document, *args, **kwargs)
        return self.apply(verb, dict(list(bound.arguments.items())[1:]))

    method.__name__ = verb
    method.__qualname__ = f"Session.{verb}"
    method.__doc__ = function.__doc__
    method.edits_document = True  # type: ignore[attr-defined]
    return method


for _verb, _function in entries().items():
    if hasattr(Session, _verb):
        raise RuntimeError(f"`Session.{_verb}` が verb の入口と同じ名前で既に定義されている")
    setattr(Session, _verb, _verb_method(_verb, _function))


def _removed_ids(before: list, bodies: list) -> list:
    """投機実行の前にいて、後にいないBodyのID(前の並び順)。"""
    after = {body.id for body in bodies}
    return [body_id for body_id in before if body_id not in after]


def _removal(body_id: str, before: Any, after: Any, deviation: float, angular: float) -> Optional[dict]:
    """プレビューの `removal` の1件(`before − after` を画面の粗さで測ったもの)。削られる部分が無ければ None。"""
    try:
        part = kernel.removed_part(before, after)
        if part is None:
            return None
        return {"body_id": body_id, "geometry": kernel.tessellate(part, deviation, angular)}
    except Exception as error:  # noqa: BLE001  赤い表示は補助なので、求められなくてもプレビュー(変えた後の形)は止めない
        print(f"preview removal: {body_id} を求められなかった({type(error).__name__}: {error})", file=sys.stderr)
        return None
