"""ws_server.py — FastAPI + WebSocket サーバー。スレッド→非同期ブリッジを提供する。"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from pipeline import run_summary_pipeline, run_impression_pipeline

# ---------------------------------------------------------------------------
# グローバル状態（main.py から注入される）
# ---------------------------------------------------------------------------

# スレッドから asyncio へのブリッジキュー
_outbox: queue.Queue = queue.Queue()

# 手動分析トリガー用イベント
analyze_event: threading.Event = threading.Event()

# 文字起こしバッファ（main.py から set_buffer() で注入）
_transcript_buffer = None


def set_buffer(buf) -> None:
    """TranscriptBuffer を登録する。main.py から呼び出す。"""
    global _transcript_buffer
    _transcript_buffer = buf

# 接続中の WebSocket クライアント一覧
_clients: list[WebSocket] = []
_clients_lock = asyncio.Lock()

# ---------------------------------------------------------------------------
# FastAPI アプリ
# ---------------------------------------------------------------------------

BASE = Path(__file__).parent
app = FastAPI()
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
async def index() -> HTMLResponse:
    html = (BASE / "static" / "panel.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.post("/api/analyze")
async def trigger_analyze():
    """今すぐ分析ボタン用エンドポイント。"""
    analyze_event.set()
    return {"status": "triggered"}


@app.post("/api/summary")
async def generate_summary():
    """会議全体の要約を生成してファイルに保存するエンドポイント。"""
    if _transcript_buffer is None or _transcript_buffer.is_empty():
        return {"status": "error", "message": "文字起こしがありません。音声を受信してから再度お試しください。"}

    transcript = _transcript_buffer.get_full()

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, run_summary_pipeline, transcript)

    # Markdown ファイルとして保存
    summaries_dir = BASE / "summaries"
    summaries_dir.mkdir(exist_ok=True)
    filename = f"summary_{time.strftime('%Y%m%d_%H%M%S')}.md"
    save_path = summaries_dir / filename

    md_lines = [
        f"# 会議要約",
        f"",
        f"生成日時: {result['generated_at']}",
        f"",
        f"## 概要",
        f"",
        result["overview"],
        f"",
    ]
    if result["decisions"]:
        md_lines += ["## 決定事項", ""]
        for d in result["decisions"]:
            md_lines.append(f"- {d}")
        md_lines.append("")
    if result["action_items"]:
        md_lines += ["## アクションアイテム", ""]
        for a in result["action_items"]:
            md_lines.append(f"- {a}")
        md_lines.append("")
    if result["next_steps"]:
        md_lines += ["## 次のステップ", "", result["next_steps"], ""]

    save_path.write_text("\n".join(md_lines), encoding="utf-8")
    print(f"[要約] 保存完了: {save_path}")

    return {"status": "ok", "result": result, "saved_to": str(save_path)}


@app.post("/api/impression")
async def generate_impression():
    """セミナー全体の感想を生成してファイルに保存するエンドポイント。"""
    if _transcript_buffer is None or _transcript_buffer.is_empty():
        return {"status": "error", "message": "文字起こしがありません。音声を受信してから再度お試しください。"}

    transcript = _transcript_buffer.get_full()

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, run_impression_pipeline, transcript)

    summaries_dir = BASE / "summaries"
    summaries_dir.mkdir(exist_ok=True)
    filename = f"impression_{time.strftime('%Y%m%d_%H%M%S')}.md"
    save_path = summaries_dir / filename

    md_lines = [
        "# セミナー感想",
        "",
        f"生成日時: {result['generated_at']}",
        "",
        "## 全体的な感想",
        "",
        result["overall"],
        "",
    ]
    if result["highlights"]:
        md_lines += ["## 印象に残った点", ""]
        for h in result["highlights"]:
            md_lines.append(f"- {h}")
        md_lines.append("")
    if result["learnings"]:
        md_lines += ["## 学びと気づき", ""]
        for l in result["learnings"]:
            md_lines.append(f"- {l}")
        md_lines.append("")
    if result["questions"]:
        md_lines += ["## 疑問・深掘りしたい点", ""]
        for q in result["questions"]:
            md_lines.append(f"- {q}")
        md_lines.append("")

    save_path.write_text("\n".join(md_lines), encoding="utf-8")
    print(f"[感想] 保存完了: {save_path}")

    return {"status": "ok", "result": result, "saved_to": str(save_path)}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    async with _clients_lock:
        _clients.append(ws)
    try:
        while True:
            # クライアントからのメッセージは現時点では無視
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        async with _clients_lock:
            if ws in _clients:
                _clients.remove(ws)


# ---------------------------------------------------------------------------
# スレッド → asyncio ブリッジ
# ---------------------------------------------------------------------------

def enqueue_broadcast(data: dict) -> None:
    """Python スレッドから呼び出す。data を全クライアントにブロードキャストキューに積む。"""
    _outbox.put(data)


async def _drain_outbox() -> None:
    """asyncio タスク。_outbox を 0.3 秒ごとにポーリングして WebSocket ブロードキャスト。"""
    while True:
        await asyncio.sleep(0.3)
        while not _outbox.empty():
            try:
                data = _outbox.get_nowait()
            except queue.Empty:
                break
            msg = json.dumps(data, ensure_ascii=False)
            async with _clients_lock:
                dead = []
                for ws in _clients:
                    try:
                        await ws.send_text(msg)
                    except Exception:
                        dead.append(ws)
                for ws in dead:
                    _clients.remove(ws)


@app.on_event("startup")
async def _startup() -> None:
    asyncio.create_task(_drain_outbox())
