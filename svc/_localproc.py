"""Shared helper for LOCAL always-on python widgets/watchers (this machine, GUI or console).
Underscore-prefixed so the service loader skips it (it's a helper, not a SERVICE). Each such
service just declares a script + a cmdline match string and reuses check/up/down here.

Detection is PIDFILE-based (fast: tasklist by PID) — WMI Win32_Process CommandLine enumeration is
~45s here, far too slow for a status check. up() pays that WMI cost ONCE to ADOPT an already-running
manual instance (so singleton GUI widgets are never double-launched); check()/down() never touch WMI.
"""
from __future__ import annotations
import os, subprocess, ctypes

HOME = r"C:\Users\you"
PYW = os.path.join(HOME, r"AppData\Local\Programs\Python\Python311\pythonw.exe")
PY = os.path.join(HOME, r"AppData\Local\Programs\Python\Python311\python.exe")
STATE = r"C:\.grey\services\_state"


def _ps(cmd: str, timeout: int = 90) -> str:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return f"ps error: {e}"


def _pidfile(name: str) -> str:
    return os.path.join(STATE, f"{name}.pid")


def _pid_alive(pid: str) -> bool:
    # Instant, no subprocess: OpenProcess + GetExitCodeProcess (tasklist/WMI are slow here).
    try:
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def _wmi_pid(match: str) -> str:
    """SLOW (~45s WMI). Only used by up() to adopt an existing instance. '' if none."""
    ps = ("(Get-CimInstance Win32_Process -Filter 'name=\"pythonw.exe\" or name=\"python.exe\"' | "
          f"Where-Object {{ $_.CommandLine -match '{match}' }} | Select-Object -First 1).ProcessId")
    out = _ps(ps, timeout=90).strip()
    return out if out.isdigit() else ""


def check(name: str, label: str) -> dict:
    pf = _pidfile(name)
    if not os.path.exists(pf):
        return {"up": False, "detail": f"{label} not tracked (no pidfile)"}
    pid = open(pf, encoding="utf-8").read().strip()
    alive = _pid_alive(pid)
    return {"up": alive, "detail": f"pid {pid}" + ("" if alive else " (stale pidfile)")}


def up(name: str, script: str, match: str, label: str, gui: bool = True) -> str:
    pf = _pidfile(name)
    os.makedirs(STATE, exist_ok=True)
    c = check(name, label)
    if c["up"]:
        return f"already up ({c['detail']})"
    # Adopt an instance the user started by hand (avoid a duplicate singleton widget).
    existing = _wmi_pid(match)
    if existing:
        open(pf, "w", encoding="utf-8").write(existing)
        return f"adopted running {label} (pid {existing})"
    exe = PYW if gui else PY
    path = script if os.path.isabs(script) else os.path.join(HOME, script)
    style = "Hidden" if gui else "Minimized"
    ps = (f"(Start-Process -FilePath '{exe}' -ArgumentList '\"{path}\"' "
          f"-WorkingDirectory '{HOME}' -WindowStyle {style} -PassThru).Id")
    out = _ps(ps, timeout=30).strip()
    if out.isdigit():
        open(pf, "w", encoding="utf-8").write(out)
        return f"started {label} (pid {out})"
    return f"launch attempted, {label} not confirmed: {out[-80:]}"


def down(name: str, match: str, label: str) -> str:
    pf = _pidfile(name)
    pid = ""
    if os.path.exists(pf):
        pid = open(pf, encoding="utf-8").read().strip()
    if pid and _pid_alive(pid):
        _ps(f"Stop-Process -Id {pid} -Force", timeout=20)
        try:
            os.remove(pf)
        except OSError:
            pass
        return f"stopped {label} (pid {pid})"
    # Not tracked/alive — fall back to WMI to catch a manual instance.
    wpid = _wmi_pid(match)
    if wpid:
        _ps(f"Stop-Process -Id {wpid} -Force", timeout=20)
        try:
            os.remove(pf)
        except OSError:
            pass
        return f"stopped {label} (pid {wpid}, untracked)"
    return f"{label} not running"
