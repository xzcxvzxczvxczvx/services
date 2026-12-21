"""Service interface. A *service* is one always-on thing this machine manages (a daemon, a
browser, a VM, a tunnel). Add a service = drop a `svc/<name>.py` that defines `SERVICE = <Service>`.

Each service answers three questions uniformly:
  check() -> {"up": bool, "detail": str}   is it running? (health)
  up()    -> str                            ensure it's running (start/restart); return a message
  down()  -> str                            stop it; return a message
"""
from __future__ import annotations


class Service:
    name = "service"
    desc = ""
    # Optional metadata a service may set (surfaced by services.py):
    #   group : str   -> sections it in `status` (e.g. "ops", "servers")
    #   port  : int   -> its listening port (the `servers` forwarder + docs use it)
    #   db    : str|list -> the data/DB file(s) this server OWNS (shown in `docs`, backup-aware).
    #                       e.g. db = "problems.db"  -> "who has which db" is answerable per server.
    group = ""
    port = None
    db = None

    def check(self) -> dict:
        return {"up": False, "detail": "no check implemented"}

    def up(self) -> str:
        return "up() not implemented for " + self.name

    def down(self) -> str:
        return "down() not implemented for " + self.name

    def actions(self) -> dict:
        """Service-SPECIFIC commands beyond up/down/check. Return {name: (one_line_help, callable)}
        where callable(args: list[str]) -> str. This is the clean extension point: the CLI stays
        generic (`services.py run <svc> <action> args...`) and each service exposes its own verbs
        (node1.exec/put/get, daemon.events/logs, browser.launch, ...). Empty = only up/down/check."""
        return {}

    def autostart(self) -> dict | None:
        """Does this service run at Windows logon/boot, and is that enabled? Return
        {"enabled": bool, "mechanism": str, "detail": str} or None if this service does not
        manage autostart (up/down only controls the live process, not boot behavior).
        `mechanism` is human text like 'startup-folder' or 'scheduled-task'."""
        return None

    def autostart_set(self, on: bool) -> str:
        """Enable (on=True) or disable the boot/logon autostart. Only meaningful when
        autostart() returns a dict. Default: unsupported."""
        return f"autostart not managed for {self.name}"
