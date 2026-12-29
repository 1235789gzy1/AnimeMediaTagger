"""Local Windows/Linux launcher for AnimeMediaTagger Master server (no Docker needed)."""
from __future__ import annotations

import os
import socket
import sys
import uvicorn
from app.config import settings


def pick_available_port(host: str, preferred: int) -> int:
    for p in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    return preferred


if __name__ == "__main__":
    pref = int(os.environ.get("AMT_PORT") or settings.port)
    if len(sys.argv) >= 2 and sys.argv[1].isdigit():
        pref = int(sys.argv[1])
    port = pick_available_port(settings.host, pref)
    if port != pref:
        print(f"[Info] 端口 {pref} 已被其他程序占用，已自动切换至可用端口: {port}")
    print(f"[AnimeMediaTagger] Web 界面地址: http://127.0.0.1:{port}")
    uvicorn.run("app.main:app", host=settings.host, port=port, reload=False)
