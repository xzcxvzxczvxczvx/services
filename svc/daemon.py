"""Service: the cockpit SDK-agent daemon (`cockpit serve`). The always-on host that runs long
background agents via the SDK. This is the local equivalent of 'is node1 up' — 'is the agent host up'.
"""
from __future__ import annotations
import os, sys, subprocess
from base import Service

COCKPIT = r"C:\.grey\claudemem\cockpit.py"
STORE = r"C:\.grey\claudemem_store"
PIDFILE = os.path.join(STORE, "_daemon.pid")


def _pid_alive(pid: str) -> bool:
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                           capture_output=True, text=True, timeout=10)
        return pid in (r.stdout or "")
    except Exception:
        return False


class _Daemon(Service):
    name = "cockpit-daemon"
    desc = "cockpit SDK agent host (cockpit serve) — runs long background agents"

    def check(self) -> dict:
        if not os.path.exists(PIDFILE):
            return {"up": False, "detail": "no _daemon.pid (never started)"}
        pid = open(PIDFILE, encoding="utf-8").read().strip()
        alive = _pid_alive(pid)
        return {"up": alive, "detail": f"pid {pid}" + ("" if alive else " (stale pidfile)")}

    def up(self) -> str:
        c = self.check()
        if c["up"]:
            return f"already up ({c['detail']})"
        # clear a stale STOP sentinel left by a prior down() — else the daemon boots and immediately
        # drains ("STOP seen") because down() writes STOP even when nothing was running.
        stop = os.path.join(STORE, "_cmdq", "STOP")
        try:
            os.remove(stop)
        except OSError:
            pass
        # HEADLESS start = python.exe + CREATE_NO_WINDOW (the proven rps.py pattern). This gives the
        # daemon a HIDDEN console; when it later spawns the `claude` CLI (a console app) via the SDK,
        # the child INHERITS that hidden console -> no window. (pythonw/DETACHED = NO console -> the
        # console-app child allocates its OWN visible window. That was the empty terminal.)
        NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen([sys.executable, COCKPIT, "serve"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, close_fds=True)
        return "started cockpit serve (headless via CREATE_NO_WINDOW)"

    def down(self) -> str:
        stop = os.path.join(STORE, "_cmdq", "STOP")
        os.makedirs(os.path.dirname(stop), exist_ok=True)
        open(stop, "w").write("stop")
        return "wrote STOP sentinel (daemon will drain and exit)"

    def actions(self) -> dict:
        return {"events": ("tail the completion events (_events.jsonl)", self._events),
                "logs": ("tail the daemon log (_daemon.log)", self._logs)}

    def _tail(self, path, n=20) -> str:
        try:
            return "".join(open(path, encoding="utf-8").readlines()[-n:]).rstrip() or "(empty)"
        except OSError:
            return f"(no {os.path.basename(path)})"

    def _events(self, args) -> str:
        return self._tail(os.path.join(STORE, "_events.jsonl"), int(args[0]) if args else 20)

    def _logs(self, args) -> str:
        return self._tail(os.path.join(STORE, "_daemon.log"), int(args[0]) if args else 20)


SERVICE = _Daemon()
