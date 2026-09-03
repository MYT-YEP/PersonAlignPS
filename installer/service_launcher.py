"""Console launcher for the packaged PersonAlignPS local service."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from server_unified import VERSION, main


HOST = os.environ.get("PERSON_ALIGN_HOST", "127.0.0.1")
PORT = int(os.environ.get("PERSON_ALIGN_PORT", "8765"))
HEALTH_URL = f"http://{HOST}:{PORT}/health"


def _configure_console() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleTitleW("人物自动对齐 - 本地服务")
    except Exception:
        pass


def _running_version() -> str | None:
    try:
        with urlopen(HEALTH_URL, timeout=1.5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, ValueError):
        return None
    if payload.get("ok"):
        return str(payload.get("version", "未知"))
    return None


def run() -> int:
    _configure_console()
    print("=" * 58)
    print(f"  人物自动对齐本地服务 v{VERSION}")
    print("  制作人 / 版权所有：麦芽糖的羟基")
    print("=" * 58)

    running = _running_version()
    if running:
        print(f"\n本地服务已经在运行，版本：{running}")
        if running != VERSION:
            print(f"请关闭旧服务，再启动本程序。当前面板需要 {VERSION} 服务。")
            input("\n按回车键关闭...")
            return 1
        print("可直接返回 Photoshop 使用插件。")
        time.sleep(4)
        return 0

    print(f"\n正在启动服务：http://{HOST}:{PORT}")
    print("使用插件期间请保持此窗口开启；关闭窗口即停止服务。\n")
    try:
        main()
    except OSError as exc:
        print(f"\n服务启动失败：{exc}")
        print("请确认 8765 端口未被其他程序占用。")
        input("\n按回车键关闭...")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
