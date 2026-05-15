"""transcriber.py — faster-whisper による STT と TranscriptBuffer の管理。"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from typing import Optional

import numpy as np
from faster_whisper import WhisperModel

BUFFER_SECONDS = 300  # 5 分ローリングウィンドウ
MODEL_SIZE = "base"


class TranscriptBuffer:
    """スレッドセーフなタイムスタンプ付き文字起こしバッファ。"""

    def __init__(self, max_seconds: int = BUFFER_SECONDS) -> None:
        self._max_seconds = max_seconds
        self._lock = threading.Lock()
        # deque 要素: {"time": float, "text": str}
        self._entries: deque[dict] = deque()

    def add(self, text: str, timestamp: Optional[float] = None) -> None:
        if timestamp is None:
            timestamp = time.time()
        with self._lock:
            self._entries.append({"time": timestamp, "text": text})
            self._evict()

    def _evict(self) -> None:
        """古すぎるエントリを削除する（ロック保持中に呼ぶこと）。"""
        cutoff = time.time() - self._max_seconds
        while self._entries and self._entries[0]["time"] < cutoff:
            self._entries.popleft()

    def get_full(self) -> str:
        """バッファ全体のテキストを返す。"""
        with self._lock:
            self._evict()
            return " ".join(e["text"] for e in self._entries)

    def get_recent(self, seconds: int = 120) -> str:
        """直近 seconds 秒分のテキストを返す。"""
        cutoff = time.time() - seconds
        with self._lock:
            self._evict()
            return " ".join(e["text"] for e in self._entries if e["time"] >= cutoff)

    def get_preview(self, chars: int = 200) -> str:
        """最後の chars 文字を返す（UI プレビュー用）。"""
        return self.get_full()[-chars:]

    def is_empty(self) -> bool:
        with self._lock:
            self._evict()
            return len(self._entries) == 0


def transcribe_loop(
    audio_queue: "queue.Queue[np.ndarray]",
    buffer: TranscriptBuffer,
    stop_event: threading.Event,
    status: Optional[dict] = None,
) -> None:
    """
    audio_queue からチャンクを取り出し、faster-whisper で文字起こしして
    buffer に追加する。stop_event がセットされると停止する。
    """
    if status is not None:
        status["stt_ready"] = False
        status["stt_processing"] = False

    print("Whisper モデルをロード中 (base, CPU int8)...")
    model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")
    print("Whisper モデル準備完了。")

    if status is not None:
        status["stt_ready"] = True

    while not stop_event.is_set():
        try:
            audio: np.ndarray = audio_queue.get(timeout=1.0)
        except queue.Empty:
            if status is not None:
                status["stt_processing"] = False
            continue

        if status is not None:
            status["stt_processing"] = True

        segments, _ = model.transcribe(audio, language="ja", beam_size=1)
        text = " ".join(seg.text.strip() for seg in segments).strip()

        if status is not None:
            status["stt_processing"] = False

        if text:
            buffer.add(text)
            print(f"[STT] {text[:80]}{'...' if len(text) > 80 else ''}")
