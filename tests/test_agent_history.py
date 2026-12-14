"""履歴の契約: 済んだ依頼は「人の発話 + AIの最終返答」だけが残り、相手の文脈長に当たったら
古い依頼を半分まとめて捨ててやり直す。

落ちたら、(a) 会話が続くと文脈が尽きて以後の依頼がすべて失敗する、(b) 古いツール結果が残って
モデルが今は無い状態を信じる、(c) 前の依頼を指す言い方(「同じように」)が通じない、のどれかに
戻っている。
"""
from __future__ import annotations

import json

from duocad.agent import AgentLoop, Limits, ProviderError
from duocad.agent.loop import FIRST_LOOK, _condensed, _unfinished_note
from duocad.agent.providers import (
    AssistantTurn,
    ProviderContextOverflow,
    ProviderReply,
    ToolCall,
    ToolResult,
    ToolResultTurn,
    UserTurn,
)
from duocad.mcp_server import DocumentTools
from duocad.net.ws import AI_LIMITS
from duocad.server import Session
from agent_support import RecordedProvider, spoke, tool_use


class SizedProvider(RecordedProvider):
    """文脈長を名乗るプロバイダ(llama-server の `/props` に当たる)。"""

    def __init__(self, replies, *, n_ctx: int) -> None:
        super().__init__(replies)
        self.n_ctx = n_ctx

    def context_size(self) -> int:
        return self.n_ctx


def tools() -> DocumentTools:
    return DocumentTools(Session(0.2))


def shape(request: dict) -> list[str]:
    return [type(turn).__name__ for turn in request["turns"]]


def said(request: dict) -> list[str]:
    return [turn.text for turn in request["turns"] if isinstance(turn, UserTurn)]


def reply(*, text: str = "", calls: bool = False, stop: str, prompt: int, completion: int) -> ProviderReply:
    tool_calls = (ToolCall(id="c1", name="describe_document", arguments={}),) if calls else ()
    return ProviderReply(
        text=text,
        tool_calls=tool_calls,
        stop_reason=stop,
        stop=stop,
        usage={"prompt_tokens": prompt, "completion_tokens": completion},
    )


def test_a_finished_request_keeps_only_what_was_said():
    provider = RecordedProvider([tool_use("describe_document", {}), spoke("ボディは無い"), spoke("はい")])
    loop = AgentLoop(tools(), provider)
    loop.run("文書を調べて")
    loop.run("ありがとう")

    assert shape(provider.requests[1]) == ["UserTurn", "AssistantTurn", "ToolResultTurn"]
    assert shape(provider.requests[2]) == ["UserTurn", "AssistantTurn", "UserTurn"]
    kept = provider.requests[2]["turns"][1]
    assert kept.text == "ボディは無い" and kept.tool_calls == ()


def test_a_request_that_did_not_finish_leaves_a_note_where_the_answer_would_be():
    """発話が2つ続く履歴を作らない(役割の交互を要求するテンプレートがある)。"""
    provider = RecordedProvider([tool_use("describe_document", {}), ProviderError("HTTP 500"), spoke("はい")])
    loop = AgentLoop(tools(), provider)
    assert loop.run("調べて").status == "provider_error"
    loop.run("もう一度")

    assert shape(provider.requests[2]) == ["UserTurn", "AssistantTurn", "UserTurn"]
    note = provider.requests[2]["turns"][1].text
    assert "最後まで進まなかった" in note and "describe_document" in note


def test_the_loop_looks_at_the_document_before_the_model_has_to():
    """落ちたら、依頼のたびに `describe_document` の1往復を払う状態に戻っている。"""
    seen: list = []
    provider = RecordedProvider([spoke("ボディは無い")])
    loop = AgentLoop(tools(), provider, first_look=FIRST_LOOK, progress=lambda *call: seen.append(call))
    run = loop.run("調べて")

    asked, looked, found = provider.requests[0]["turns"]
    assert asked == UserTurn("調べて"), "人の言葉に何かを書き足している"
    assert [call.name for call in looked.tool_calls] == ["describe_document", "get_selection"]
    assert json.loads(found.results[0].content)["body_count"] == 0
    assert json.loads(found.results[1].content)["selection"]["count"] == 0
    # モデルが呼んだものではないので、結果にも画面の時系列にも「AIが呼んだ」と出さない
    assert run.tool_calls == () and seen == []


def test_what_was_seen_for_a_settled_request_is_dropped():
    """その時点の文書であって、いまの文書ではない。次の依頼では見直したものだけが載る。"""
    provider = RecordedProvider([spoke("a"), spoke("b")])
    loop = AgentLoop(tools(), provider, first_look=FIRST_LOOK)
    loop.run("依頼0")
    loop.run("依頼1")

    assert shape(provider.requests[1]) == [
        "UserTurn", "AssistantTurn", "UserTurn", "AssistantTurn", "ToolResultTurn"
    ]


def test_a_look_that_fails_does_not_stop_the_request():
    """取れなければ置かずに進む(モデルは自分で呼べる)。"""
    provider = RecordedProvider([spoke("はい")])
    run = AgentLoop(tools(), provider, first_look=("no_such_tool",)).run("調べて")

    assert run.status == "completed"
    assert shape(provider.requests[0]) == ["UserTurn"]


def test_a_request_that_stopped_does_not_claim_the_look_as_its_own_work():
    """途中で止まった依頼の注記に載せるのは、モデルが実行したツールだけ。"""
    provider = RecordedProvider([ProviderError("HTTP 500"), spoke("はい")])
    loop = AgentLoop(tools(), provider, first_look=FIRST_LOOK)
    loop.run("調べて")
    loop.run("もう一度")

    note = provider.requests[1]["turns"][1].text
    assert "ツールは実行していない" in note and "describe_document" not in note


def test_a_large_document_is_seen_by_its_counts_only():
    """一覧を依頼のたびに読ませない(要るときにモデルが呼び直すほうが安い)。"""
    bodies = [{"body_id": f"body-{index:04d}", "name": "solid", "volume": 1.0} for index in range(200)]
    large = {"units": "mm", "body_count": 200, "bodies": bodies, "selection": {"items": bodies, "count": 200}}

    small = json.dumps(_condensed(large), ensure_ascii=False)

    assert len(small) < 400
    assert '"body_count": 200' in small and "200件" in small and "body-0199" not in small
    assert _condensed({"bodies": bodies[:2]}) == {"bodies": bodies[:2]}, "小さい結果まで畳んでいる"


def test_an_overflow_drops_the_older_half_and_retries_the_same_request():
    replies = [spoke(f"返事{index}") for index in range(4)]
    provider = RecordedProvider(replies + [ProviderContextOverflow("exceeds the available context size"), spoke("やり直せた")])
    loop = AgentLoop(tools(), provider)
    for index in range(4):
        loop.run(f"依頼{index}")
    run = loop.run("依頼4")

    assert run.status == "completed" and run.text == "やり直せた"
    assert said(provider.requests[4]) == ["依頼0", "依頼1", "依頼2", "依頼3", "依頼4"]
    assert said(provider.requests[5]) == ["依頼2", "依頼3", "依頼4"]
    assert run.turns == 1, "断られた往復を数えている"


def test_an_overflow_with_nothing_left_to_drop_says_so():
    """今の依頼だけで収まらないなら、障害ではなくそのことを返す。"""
    run = AgentLoop(tools(), RecordedProvider([ProviderContextOverflow("exceeds")])).run("巨大な依頼")

    assert run.status == "context_overflow"


def test_room_for_one_more_answer_is_made_before_the_next_request():
    """収まりはするが書く余地が無い、という往復を作らない(実測のトークン数で判定する)。"""
    crowded = reply(calls=True, stop="tool_use", prompt=880, completion=30)
    provider = SizedProvider([spoke("a"), spoke("b"), crowded, spoke("終わり")], n_ctx=1000)
    loop = AgentLoop(tools(), provider, limits=Limits(max_tokens=100))
    for index in range(3):
        loop.run(f"依頼{index}")

    assert said(provider.requests[2]) == ["依頼0", "依頼1", "依頼2"]
    assert said(provider.requests[3]) == ["依頼1", "依頼2"]


def test_an_answer_cut_by_the_context_running_out_is_retried_with_room():
    """文脈の残りが尽きて切れた応答を「出力の上限」として返さない。"""
    cut = reply(text="途中", stop="max_tokens", prompt=990, completion=10)
    provider = SizedProvider([spoke("a"), spoke("b"), cut, spoke("書けた")], n_ctx=1000)
    loop = AgentLoop(tools(), provider, limits=Limits(max_tokens=100))
    loop.run("依頼0")
    loop.run("依頼1")
    run = loop.run("依頼2")

    assert run.status == "completed" and run.text == "書けた"
    assert said(provider.requests[3]) == ["依頼1", "依頼2"]


def test_the_room_kept_for_the_next_answer_can_be_smaller_than_the_output_cap():
    """余地を `room_tokens` で分けたら、判定は出力上限ではなくそちらで行う。"""
    crowded = reply(calls=True, stop="tool_use", prompt=880, completion=30)
    provider = SizedProvider([spoke("a"), spoke("b"), crowded, spoke("終わり")], n_ctx=1000)
    loop = AgentLoop(tools(), provider, limits=Limits(max_tokens=1000, room_tokens=50))
    for index in range(3):
        loop.run(f"依頼{index}")

    assert said(provider.requests[3]) == ["依頼0", "依頼1", "依頼2"]


def test_llama_server_keeps_an_earlier_request_on_a_16k_context():
    """落ちたら、文脈長 16,384 の llama-server で、ツールを呼ぶたびに古い依頼が捨てられ、そこで言った寸法を
    モデルが見失う(出力上限 16,384 をそのまま余地にした状態)。"""
    fillet = ProviderReply(
        tool_calls=(ToolCall(id="c1", name="fillet", arguments={"radius": 3}),),
        stop_reason="tool_calls",
        stop="tool_use",
        usage={"prompt_tokens": 8000, "completion_tokens": 100},
    )
    provider = SizedProvider([spoke("了解"), spoke("了解"), fillet, spoke("終わり")], n_ctx=16384)
    loop = AgentLoop(tools(), provider, limits=AI_LIMITS["openai_compat"])
    loop.run("丸める半径は3mmにして")
    loop.run("半径は3mmのまま覚えておいて")
    loop.run("この辺をその半径で丸めて")

    assert said(provider.requests[-1])[0] == "丸める半径は3mmにして"


def test_a_request_that_already_ended_does_not_cost_older_history():
    """終わった依頼のツール往復は次の `run()` が畳む。その前に古い依頼まで捨てるのは早すぎる。"""
    ended = reply(text="終わり", stop="end_turn", prompt=950, completion=5)
    provider = SizedProvider([spoke("a"), ended, spoke("c")], n_ctx=1000)
    loop = AgentLoop(tools(), provider, limits=Limits(max_tokens=100))
    for index in range(3):
        loop.run(f"依頼{index}")

    assert said(provider.requests[2]) == ["依頼0", "依頼1", "依頼2"]


def test_the_note_for_an_unfinished_request_keeps_what_was_passed_and_what_was_made():
    """落ちたら、打ち切られた依頼の続きを頼んだとき、モデルが寸法と作ったものの ID を引き継げない。"""
    session = Session(0.2)

    class AddCircleThenFail(RecordedProvider):
        def complete(self, **request):
            if len(self.requests) == 1:  # 2往復目: 1往復目で作ったスケッチへ円を足す
                made = session.document.sketches[0].id
                self.replies.insert(0, tool_use("add_circle", {"sketch_id": made, "center": [3, 4], "diameter": 8}, "c2"))
            return super().complete(**request)

    provider = AddCircleThenFail(
        [tool_use("sketch_create", {"base_plane": "XY"}, "c1"), ProviderError("HTTP 500"), spoke("はい")]
    )
    loop = AgentLoop(DocumentTools(session), provider)
    assert loop.run("円を描いて").status == "provider_error"
    loop.run("続けて")

    sketch = session.document.sketches[0]
    note = provider.requests[-1]["turns"][1].text
    assert 'sketch_create {"base_plane":"XY"}' in note
    assert f"sketch_id={sketch.id}" in note and f"entity_id={sketch.entities[0].id}" in note
    assert '"diameter":8' in note


def test_the_note_for_an_unfinished_request_is_cut_short():
    """落ちたら、長い引数や多数の呼び出しの注記が、捨てられるまで毎回読まれる。"""
    calls = tuple(
        ToolCall(id=f"c{index}", name="set_visible", arguments={"body_id": "x" * 2000, "visible": True})
        for index in range(100)
    )
    turns = [
        UserTurn("やって"),
        AssistantTurn(text="", tool_calls=calls),
        ToolResultTurn(tuple(ToolResult(call_id=c.id, name=c.name, content="{}", ok=True) for c in calls)),
    ]

    note = _unfinished_note(turns)

    assert len(note) < 5000 and "x" * 500 not in note
    assert "省いた" in note, "省いた件があることを言っていない"


def test_what_is_remembered_says_which_requests_did_not_finish():
    """落ちたら、画面の出し直しに未完の注記(モデル向けの文)が返答として出る。後の依頼を挟むと化けるのも同じ。"""
    provider = RecordedProvider(
        [spoke("ボディは無い"), tool_use("describe_document", {}), ProviderError("HTTP 500"), spoke("はい")]
    )
    loop = AgentLoop(tools(), provider, first_look=FIRST_LOOK)
    loop.run("調べて")
    loop.run("作って")
    before = loop.remembered()
    loop.run("もう一度")

    assert before == [{"prompt": "調べて", "reply": "ボディは無い"}, {"prompt": "作って", "reply": None, "ran": 1}]
    assert loop.remembered() == before + [{"prompt": "もう一度", "reply": "はい"}]
