"""Service: node1 — the remote work box, wrapped as a LOCAL service so `rps` lives UNDER the control
plane. check() = reachability; actions expose the rps verbs (exec/put/get) so Claude runs
`services.py run node1 exec "<ps>"` instead of hand-invoking rps.py. (Separately, peers.json federates
to node1's OWN services.py; this service is the transport/client to node1.)
"""
from __future__ import annotations
import os, subprocess
from base import Service

RPS = r"C:/Users/you/e/set3/sniper/code/stealth/re/rps.py"


def _rps(rps_args: list, timeout=90) -> str:
    try:
        r = subprocess.run(["python", RPS, *rps_args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip() or "(no output)"
    except Exception as e:
        return f"rps error: {e}"


class _Node1(Service):
    name = "node1"
    desc = "remote work box (stealth browser, VMs, harvests) — via rps"

    def check(self) -> dict:
        out = _rps(["-c", "echo UP"], timeout=40)
        up = "UP" in out
        return {"up": up, "detail": "reachable via rps" if up else f"unreachable: {out[:60]}"}

    def actions(self) -> dict:
        return {"exec": ("run a PowerShell command on node1: exec <ps...>", self._exec),
                "put": ("upload a file: put <local> <remote>", self._put),
                "get": ("download a file: get <remote> <local>", self._get)}

    def _exec(self, args) -> str:
        return _rps(["-c", " ".join(args)]) if args else "usage: run node1 exec <powershell...>"

    def _put(self, args) -> str:
        return _rps(["--put", *args]) if len(args) == 2 else "usage: run node1 put <local> <remote>"

    def _get(self, args) -> str:
        return _rps(["--get", *args]) if len(args) == 2 else "usage: run node1 get <remote> <local>"


SERVICE = _Node1()
