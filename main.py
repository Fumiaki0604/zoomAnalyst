"""main.py — Zoom アナリスト エントリポイント。"""
from __future__ import annotations

import io
import os
import queue
import sys
import threading
import time
import webbrowser

from dotenv import load_dotenv

load_dotenv()

if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

from capture import find_cable_output, list_input_devices, capture_loop
from transcriber import TranscriptBuffer, transcribe_loop
from pipeline import run_pipeline
from ws_server import app as server_app, enqueue_broadcast, analyze_event, set_buffer

import uvicorn

BANNER = """
╔══════════════════════════════════════════════╗
║   Zoom アナリスト  (リアルタイム会議分析)   ║
╚══════════════════════════════════════════════╝
"""

PORT = 8766
ANALYSIS_INTERVAL = 90  # 秒


def select_device() -> int:
    """CABLE Output を自動検出、見つからなければ選択メニューを表示。"""
    idx = find_cable_output()
    if idx is not None:
        devices = list_input_devices()
        name = next((d["name"] for d in devices if d["index"] == idx), "CABLE Output")
        print(f"CABLE Output を自動検出: [{idx}] {name}")
        return idx

    print("\n利用可能な入力デバイス:")
    devices = list_input_devices()
    for d in devices:
        print(f"  [{d['index']}] {d['name']}")

    while True:
        try:
            idx = int(input("\nデバイス番号を入力してください: ").strip())
            if any(d["index"] == idx for d in devices):
                return idx
            print("無効な番号です。再度入力してください。")
        except ValueError:
            print("数字を入力してください。")


def analysis_loop(
    buffer: TranscriptBuffer,
    status: dict,
    stop_event: threading.Event,
) -> None:
    """90 秒ごと、または手動トリガーで LangGraph パイプラインを実行する。"""
    last_run = time.time()
    status["last_analysis_at"] = last_run

    while not stop_event.is_set():
        now = time.time()
        triggered = analyze_event.is_set()
        interval_reached = (now - last_run) >= ANALYSIS_INTERVAL

        if triggered or interval_reached:
            analyze_event.clear()

            if buffer.is_empty():
                print("[分析] 文字起こしなし — スキップ")
            else:
                transcript = buffer.get_full()
                preview = buffer.get_preview(100)
                print(f"\n[分析開始] 文字数: {len(transcript)}")
                print(f"  プレビュー: {preview}...")

                status["analyzing"] = True
                enqueue_broadcast({"type": "transcript", "text": buffer.get_recent(120)})

                try:
                    result = run_pipeline(transcript)
                    enqueue_broadcast({"type": "analysis", "payload": result})
                    status["analysis_count"] = status.get("analysis_count", 0) + 1
                    print(f"[分析完了] キーポイント: {len(result.get('keypoints', []))} 件")
                except Exception as e:
                    print(f"[分析エラー] {e}")
                finally:
                    status["analyzing"] = False

            last_run = time.time()
            status["last_analysis_at"] = last_run

        time.sleep(0.5)


def status_loop(
    buffer: TranscriptBuffer,
    status: dict,
    stop_event: threading.Event,
) -> None:
    """3 秒ごとにパイプラインの状態をブロードキャストする。"""
    while not stop_event.is_set():
        elapsed = time.time() - status.get("last_analysis_at", time.time())
        next_in = max(0, int(ANALYSIS_INTERVAL - elapsed))
        enqueue_broadcast({
            "type": "status",
            "capturing": status.get("capturing", False),
            "chunk_count": status.get("chunk_count", 0),
            "last_chunk_at": status.get("last_chunk_at"),
            "stt_ready": status.get("stt_ready", False),
            "stt_processing": status.get("stt_processing", False),
            "analyzing": status.get("analyzing", False),
            "buffer_chars": len(buffer.get_full()),
            "next_analysis_in": next_in,
            "analysis_count": status.get("analysis_count", 0),
        })
        time.sleep(3.0)


def main() -> None:
    print(BANNER)

    if not os.getenv("ANTHROPIC_API_KEY"):
        print("エラー: ANTHROPIC_API_KEY が設定されていません")
        sys.exit(1)

    device_index = select_device()

    audio_queue: queue.Queue = queue.Queue(maxsize=4)
    buffer = TranscriptBuffer()
    set_buffer(buffer)
    stop_event = threading.Event()
    _status: dict = {
        "capturing": False,
        "chunk_count": 0,
        "last_chunk_at": None,
        "stt_ready": False,
        "stt_processing": False,
        "analyzing": False,
        "buffer_chars": 0,
        "next_analysis_in": ANALYSIS_INTERVAL,
        "analysis_count": 0,
        "last_analysis_at": time.time(),
    }

    # スレッド起動
    threads = [
        threading.Thread(
            target=capture_loop,
            args=(device_index, audio_queue, stop_event, _status),
            daemon=True,
            name="capture",
        ),
        threading.Thread(
            target=transcribe_loop,
            args=(audio_queue, buffer, stop_event, _status),
            daemon=True,
            name="transcriber",
        ),
        threading.Thread(
            target=analysis_loop,
            args=(buffer, _status, stop_event),
            daemon=True,
            name="analysis",
        ),
        threading.Thread(
            target=status_loop,
            args=(buffer, _status, stop_event),
            daemon=True,
            name="status",
        ),
    ]
    for t in threads:
        t.start()

    # uvicorn をデーモンスレッドで起動
    def _run_server():
        uvicorn.run(server_app, host="127.0.0.1", port=PORT, log_level="error")

    srv = threading.Thread(target=_run_server, daemon=True, name="uvicorn")
    srv.start()
    time.sleep(1.5)

    url = f"http://127.0.0.1:{PORT}/"
    webbrowser.open(url)
    print(f"\nブラウザで開きました: {url}")
    print("Ctrl+C で終了します。\n")

    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\n終了しています...")
        stop_event.set()
        time.sleep(1)
        print("終了しました。")


if __name__ == "__main__":
    main()
