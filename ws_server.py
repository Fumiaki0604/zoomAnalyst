"""ws_server.py — FastAPI + WebSocket サーバー。スレッド→非同期ブリッジを提供する。"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

# ---------------------------------------------------------------------------
# グローバル状態（main.py から注入される）
# ---------------------------------------------------------------------------

# スレッドから asyncio へのブリッジキュー
_outbox: queue.Queue = queue.Queue()

# 手動分析トリガー用イベント
analyze_event: threading.Event = threading.Event()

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
