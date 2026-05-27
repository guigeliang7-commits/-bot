"""
小安面板启动器
==============
双击 启动面板.bat 即可启动。
自动: 检测环境 → 启动面板 → 打开浏览器
面板中可以启动/停止 Bot。
关闭此窗口将停止所有服务。
"""
import os
import sys
import time
import socket
import webbrowser
import subprocess
from pathlib import Path

PROJECT_DIR = Path(__file__).parent.resolve()
os.chdir(str(PROJECT_DIR))


# ══════════════════════════════════════
#  工具函数
# ══════════════════════════════════════

def find_free_port(start=8090):
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def kill_port(port):
    try:
        result = subprocess.run(["netstat", "-ano"], capture_output=True, text=True)
        for line in result.stdout.split("\n"):
            if f":{port}" in line and "LISTENING" in line:
                parts = line.strip().split()
                pid = parts[-1]
                if pid != "0":
                    subprocess.run(["taskkill", "/PID", pid, "/F"],
                                   capture_output=True, text=True)
    except Exception:
        pass


# ══════════════════════════════════════
#  主流程
# ══════════════════════════════════════

def main():
    print("=" * 56)
    print("  小安  ·  管理面板启动器")
    print("=" * 56)
    print(f"  项目目录: {PROJECT_DIR}")
    print()

    # ── 检查依赖 ──
    missing = []
    for mod in ("fastapi", "uvicorn"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        print(f"[!!] 缺少依赖: {', '.join(missing)}")
        print("  正在安装...")
        subprocess.run([sys.executable, "-m", "pip", "install", "fastapi", "uvicorn", "-q"])
        print()

    # ── 清理端口 ──
    PORT = find_free_port(8090)
    kill_port(PORT)
    kill_port(8080)
    time.sleep(0.3)

    url = f"http://localhost:{PORT}"
    print(f"[OK] 面板端口: {PORT}")
    print()
    print("  ┌─────────────────────────────────────────┐")
    print(f"  │  面板地址: {url:<32} │")
    print("  │  Bot 可在面板中启动/停止                   │")
    print("  │  关闭此窗口将停止所有服务                  │")
    print("  └─────────────────────────────────────────┘")
    print()

    # ── 打开浏览器 ──
    import threading
    def _open_browser():
        time.sleep(1.5)
        webbrowser.open(url)
    threading.Thread(target=_open_browser, daemon=True).start()

    # ── 直接在当前进程启动 uvicorn ──
    try:
        import uvicorn
        uvicorn.run("standalone_admin:app", host="0.0.0.0", port=PORT, log_level="info")
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"\n[错误] 启动失败: {e}")
        input("\n按回车退出...")


if __name__ == "__main__":
    main()
