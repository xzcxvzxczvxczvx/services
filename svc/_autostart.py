"""Windows autostart helpers (Startup-folder shortcuts), shared by services that boot at logon.
Underscore-prefixed -> the service loader skips it. Uses winreg only (no powershell/WMI).

Model: a service autostarts via a `<name>.lnk` in the user's Startup folder. Whether that shortcut
actually fires is ALSO gated by the OS 'StartupApproved' flag — the exact byte Task Manager toggles
when you enable/disable a startup item. So the honest status = (shortcut exists) AND (approved), and
enable/disable flips that same flag (reversible, matches Task Manager) rather than deleting the .lnk.
"""
from __future__ import annotations
import os, winreg

STARTUP_DIR = os.path.join(os.environ.get("APPDATA", ""),
                           r"Microsoft\Windows\Start Menu\Programs\Startup")
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"


def lnk_path(lnk_name: str) -> str:
    return os.path.join(STARTUP_DIR, lnk_name)


def _approved(lnk_name: str) -> bool:
    """OS 'enabled' flag for a Startup-folder item. No value => enabled by default.
    Task Manager writes a 12-byte blob; first byte 0x02=enabled, 0x03=disabled (odd = disabled)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED) as k:
            data, _ = winreg.QueryValueEx(k, lnk_name)
            return not (data and (data[0] & 1))
    except FileNotFoundError:
        return True
    except Exception:
        return True


def status(lnk_name: str) -> dict:
    present = os.path.exists(lnk_path(lnk_name))
    enabled = present and _approved(lnk_name)
    if not present:
        detail = f"no '{lnk_name}' in Startup folder"
    elif enabled:
        detail = f"'{lnk_name}' in Startup (enabled)"
    else:
        detail = f"'{lnk_name}' present but disabled (Task Manager/StartupApproved)"
    return {"enabled": enabled, "mechanism": "startup-folder", "detail": detail}


def set_enabled(lnk_name: str, on: bool) -> str:
    if not os.path.exists(lnk_path(lnk_name)):
        return f"cannot toggle: no '{lnk_name}' in Startup folder ({STARTUP_DIR})"
    blob = bytes([0x02 if on else 0x03]) + b"\x00" * 11
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _APPROVED) as k:
            winreg.SetValueEx(k, lnk_name, 0, winreg.REG_BINARY, blob)
    except Exception as e:
        return f"failed to set autostart: {e}"
    return f"autostart {'enabled' if on else 'disabled'} for '{lnk_name}'"
