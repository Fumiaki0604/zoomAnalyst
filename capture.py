"""capture.py — sounddevice を使って CABLE Output から音声をキャプチャする。"""
from __future__ import annotations

import queue
import threading
import time
from typing import Optional

import numpy as np
import sounddevice as sd

RATE = 16000
CHANNELS = 1
CHUNK_SECONDS = 15
CHUNK_FRAMES = RATE * CHUNK_SECONDS


def list_input_devices() -> list[dict]:
    """利用可能な入力デバイスの一覧を返す。"""
    devices = []
    for i, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0:
            devices.append({"index": i, "name": dev["name"]})
    return devices


def find_cable_output() -> Optional[int]:
    """CABLE Output デバイスのインデックスを自動検出して返す。見つからなければ None。"""
    for dev in list_input_devices():
        if "CABLE Output" in dev["name"]:
            return dev["index"]
    return None


def capture_loop(
    device_index: int,
    audio_queue: "queue.Queue[np.ndarray]",
    stop_event: threading.Event,
    status: Optional[dict] = None,
) -> None:
    """
    指定デバイスから音声を録音し、15 秒チャンクを audio_queue に投入する。
    stop_event がセットされると停止する。
    """
    buf: list[np.ndarray] = []
    collected = 0

    if status is not None:
        status["capturing"] = True

    def _callback(indata: np.ndarray, frames: int, time_info, sd_status) -> None:
        nonlocal collected
        mono = indata[:, 0].copy()
        buf.append(mono)
        collected += len(mono)
        if collected >= CHUNK_FRAMES:
            chunk = np.concatenate(buf[:])
            audio_queue.put(chunk[:CHUNK_FRAMES])
            buf.clear()
            collected = 0
            if status is not None:
                status["chunk_count"] = status.get("chunk_count", 0) + 1
                status["last_chunk_at"] = time.strftime("%H:%M:%S")

    with sd.InputStream(
        samplerate=RATE,
        channels=CHANNELS,
        dtype="float32",
        device=device_index,
        blocksize=1024,
        callback=_callback,
    ):
        stop_event.wait()

    if status is not None:
        status["capturing"] = False
