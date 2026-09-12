"""pipeline.py — LangGraph 2 エージェントパイプライン（状況把握 + キーポイント抽出）。"""
from __future__ import annotations

from typing import TypedDict

from langchain_anthropic import ChatAnthropic
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Pydantic 出力モデル
# ---------------------------------------------------------------------------

class SituationOutput(BaseModel):
    """会議全体の状況・文脈を把握するエージェントの出力。"""
    summary: str = Field(description="会議の現在の流れを 2〜3 文で要約する")
    topic: str = Field(description="現在議論されているメインテーマ・議題")
    mood: str = Field(description="場の雰囲気や温度感（例: 合意形成中、議論紛糾、情報共有 など）")


class KeyPoint(BaseModel):
    label: str = Field(description="キーポイントの短いタイトル（15 文字以内）")
    detail: str = Field(description="具体的な内容や背景")
    action: str = Field(default="", description="アクションアイテムがあれば記載（なければ空文字）")


class KeyPointsOutput(BaseModel):
    """重要発言・決定事項・アクションアイテムを抽出するエージェントの出力。"""
    keypoints: list[KeyPoint] = Field(description="重要ポイントのリスト（最大 6 件）")


# ---------------------------------------------------------------------------
# LangGraph ステート
# ---------------------------------------------------------------------------

class PipelineState(TypedDict):
    transcript: str          # 直近の文字起こし全文
    situation: dict          # SituationOutput.model_dump()
    keypoints: list[dict]    # list[KeyPoint.model_dump()]
    analysis_result: dict    # フロントエンドに送信する最終オブジェクト


# ---------------------------------------------------------------------------
# ヘルパー
# ---------------------------------------------------------------------------

def _llm() -> ChatAnthropic:
    return ChatAnthropic(model="claude-haiku-4-5", temperature=0)


def _truncate(text: str, max_chars: int = 8000) -> str:
    if len(text) <= max_chars:
        return text
    return "...(省略)...\n" + text[-max_chars:]


# ---------------------------------------------------------------------------
# ノード
# ---------------------------------------------------------------------------

def situation_node(state: PipelineState) -> dict:
    print("  [1/2] 状況把握中...")
    llm = _llm().with_structured_output(SituationOutput)
    transcript = _truncate(state["transcript"])
    result: SituationOutput = llm.invoke(
        f"以下はZoom会議の文字起こしです。会議の状況を分析してください。\n\n{transcript}"
    )
    return {"situation": result.model_dump()}


def keypoints_node(state: PipelineState) -> dict:
    print("  [2/2] キーポイント抽出中...")
    llm = _llm().with_structured_output(KeyPointsOutput)
    transcript = _truncate(state["transcript"])
    situation = state.get("situation", {})
    context = f"議題: {situation.get('topic', '不明')} / 雰囲気: {situation.get('mood', '不明')}"
    result: KeyPointsOutput = llm.invoke(
        f"以下はZoom会議の文字起こしです。\n背景: {context}\n\n"
        f"重要な発言・決定・アクションアイテムを抽出してください。\n\n{transcript}"
    )
    return {"keypoints": [kp.model_dump() for kp in result.keypoints]}


def compile_node(state: PipelineState) -> dict:
    import time
    result = {
        "updated_at": time.strftime("%H:%M:%S"),
        "situation": state.get("situation", {}),
        "keypoints": state.get("keypoints", []),
    }
    return {"analysis_result": result}


# ---------------------------------------------------------------------------
# グラフ構築
# ---------------------------------------------------------------------------

def build_pipeline():
    g = StateGraph(PipelineState)
    g.add_node("situation", situation_node)
    g.add_node("keypoints", keypoints_node)
    g.add_node("compile", compile_node)

    g.set_entry_point("situation")
    g.add_edge("situation", "keypoints")
    g.add_edge("keypoints", "compile")
    g.add_edge("compile", END)

    return g.compile()


def run_pipeline(transcript: str) -> dict:
    """文字起こしテキストを渡して分析結果 dict を返す。"""
    graph = build_pipeline()
    initial: PipelineState = {
        "transcript": transcript,
        "situation": {},
        "keypoints": [],
        "analysis_result": {},
    }
    final = dict(initial)
    for event in graph.stream(initial, stream_mode="updates"):
        for _, updates in event.items():
            final.update(updates)
    return final.get("analysis_result", {})


# ---------------------------------------------------------------------------
# 要約パイプライン
# ---------------------------------------------------------------------------

class SummaryOutput(BaseModel):
    """会議全体の要約エージェントの出力。"""
    overview: str = Field(description="会議全体の概要（4〜6文）")
    decisions: list[str] = Field(description="決定事項のリスト（なければ空リスト）")
    action_items: list[str] = Field(description="アクションアイテムのリスト（担当者が判明している場合は記載、なければ空リスト）")
    next_steps: str = Field(description="次のステップや今後の課題（2〜3文、不明な場合は空文字）")


class ImpressionOutput(BaseModel):
    """セミナー全体の感想エージェントの出力。"""
    overall: str = Field(description="セミナー全体を通じた感想（4〜6文、参加者の視点で一人称的に記述）")
    highlights: list[str] = Field(description="特に印象に残った発言・内容・事例（最大5件）")
    learnings: list[str] = Field(description="このセミナーから得た学びや気づき（最大5件）")
    questions: list[str] = Field(description="疑問に思ったこと・今後深掘りしたい点（最大3件、なければ空リスト）")


def run_impression_pipeline(transcript: str) -> dict:
    """文字起こし全文からセミナー感想を生成して返す。"""
    import time
    print("  [感想] セミナー全体の感想を生成中...")
    llm = _llm().with_structured_output(ImpressionOutput)
    text = _truncate(transcript, max_chars=12000)
    result: ImpressionOutput = llm.invoke(
        "以下はZoomセミナーの文字起こしです。セミナー参加者として感想を日本語で記述してください。\n\n" + text
    )
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "overall": result.overall,
        "highlights": result.highlights,
        "learnings": result.learnings,
        "questions": result.questions,
    }


def run_summary_pipeline(transcript: str) -> dict:
    """文字起こし全文から会議要約を生成して返す。"""
    import time
    print("  [要約] 会議全体を要約中...")
    llm = _llm().with_structured_output(SummaryOutput)
    text = _truncate(transcript, max_chars=12000)
    result: SummaryOutput = llm.invoke(
        "以下はZoom会議の文字起こしです。会議全体を日本語で要約してください。\n\n" + text
    )
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "overview": result.overview,
        "decisions": result.decisions,
        "action_items": result.action_items,
        "next_steps": result.next_steps,
    }
