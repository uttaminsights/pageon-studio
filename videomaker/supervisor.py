"""Keeps Pageon Studio running, always, with nobody watching.

Started by Windows at login (Startup folder) and by the desktop icon. Only one copy ever runs.
Every 20 s it checks the Studio server:
  * not running            -> start it
  * frozen (no answer 3x)  -> stop it and start a fresh one
  * older code than on disk and idle (nothing being made or uploaded) -> restart on the new code
The window can be closed or open; the server (and any video being made / uploaded) keeps going.
Log: work/supervisor.log
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("VM_PORT", 8765))
URL = f"http://127.0.0.1:{PORT}"
LOG = ROOT / "work" / "supervisor.log"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 2_000_000:  # keep the log small
            LOG.write_text(LOG.read_text(encoding="utf-8", errors="ignore")[-200_000:], encoding="utf-8")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except Exception:
        pass


def code_stamp() -> str:
    files = list((ROOT / "videomaker").glob("*.py")) + list((ROOT / "videomaker").glob("*.html"))
    return str(int(max(f.stat().st_mtime for f in files)))


def ping(timeout: float = 8) -> dict | None:
    try:
        with urllib.request.urlopen(URL + "/api/ping", timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def port_open() -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def kill_port() -> None:
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    for pid in {ln.split()[-1] for ln in out.splitlines() if f"127.0.0.1:{PORT} " in ln and "LISTENING" in ln}:
        if pid.isdigit() and int(pid) != os.getpid():
            subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True, creationflags=NO_WINDOW)
    for _ in range(40):
        if not port_open():
            return
        time.sleep(0.25)


def pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def start_server() -> subprocess.Popen:
    env = dict(os.environ, VM_CHILD="1", VM_NO_BROWSER="1", VM_PORT=str(PORT))
    p = subprocess.Popen([pythonw(), "-m", "videomaker.dashboard"], cwd=str(ROOT), env=env,
                         creationflags=NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log(f"started server pid={p.pid}")
    for _ in range(60):  # up to 30 s to come up
        if ping(2):
            return p
        time.sleep(0.5)
    log("server slow to start")
    return p


def single_instance() -> bool:
    """Windows named mutex: a second supervisor exits at once."""
    if sys.platform != "win32":
        return True
    import ctypes
    k = ctypes.windll.kernel32
    single_instance.handle = k.CreateMutexW(None, False, f"Local\\PageonStudioSupervisor{PORT}")  # keep it alive
    return k.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def main() -> None:
    if not single_instance():
        return
    log("supervisor running")
    fails = 0
    while True:
        try:
            info = ping()
            if info:
                fails = 0
                idle = not info.get("busy") and not info.get("uploading")
                if info.get("stamp") != code_stamp() and idle:
                    log("new code on disk -> restarting server")
                    kill_port()
                    start_server()
            elif not port_open():
                fails = 0
                log("server not running -> starting")
                start_server()
            else:
                fails += 1
                log(f"server not answering ({fails}/3)")
                if fails >= 3:
                    log("server frozen -> restarting")
                    kill_port()
                    start_server()
                    fails = 0
        except Exception as e:  # the guardian itself never dies
            log(f"supervisor error: {e}")
        time.sleep(20)


if __name__ == "__main__":
    main()
