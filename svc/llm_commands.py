"""Service: llm-commands — a catalog of YOUR Claude/slash commands, grouped for quick reference.

Not a daemon: it's a registry you view + edit. Register a whole GROUP of related commands (e.g.
"Writing style") or an INDIVIDUAL command. `run llm-commands list` prints the catalog; add/rm keep
it current. Config = llm_commands.json at the services root.

  services.py run llm-commands list
  services.py run llm-commands add /cmd "Group Name" one line of help...   (group "-" = ungrouped)
  services.py run llm-commands add-group "Group Name"
  services.py run llm-commands rm /cmd
"""
from __future__ import annotations
import json, os
from base import Service

ROOT = os.environ.get("SERVICES_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "llm_commands.json")

# Seeded on first run if the config doesn't exist yet.
_DEFAULT = {
    "groups": {
        "Writing style": [
            {"cmd": "/write-1", "desc": "my writing voice — draft or rewrite anything so it sounds like me"}
        ]
    },
    "ungrouped": []
}


def _load() -> dict:
    if not os.path.exists(CFG):
        _save(_DEFAULT)
        return json.loads(json.dumps(_DEFAULT))
    try:
        d = json.load(open(CFG, encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(_DEFAULT))
    d.setdefault("groups", {})
    d.setdefault("ungrouped", [])
    return d


def _save(d: dict) -> None:
    json.dump(d, open(CFG, "w", encoding="utf-8"), indent=2, ensure_ascii=False)


def _counts(d: dict) -> tuple[int, int]:
    n = len(d.get("ungrouped", []))
    for cmds in d.get("groups", {}).values():
        n += len(cmds)
    return n, len(d.get("groups", {}))


def _render(d: dict) -> str:
    lines = ["LLM COMMANDS"]
    for gname, cmds in d.get("groups", {}).items():
        lines.append(f"\n[{gname}]")
        if not cmds:
            lines.append("  (empty)")
        for c in cmds:
            lines.append(f"  {c['cmd']:<14} {c.get('desc','')}")
    ung = d.get("ungrouped", [])
    if ung:
        lines.append("\n[ungrouped]")
        for c in ung:
            lines.append(f"  {c['cmd']:<14} {c.get('desc','')}")
    n, g = _counts(d)
    lines.append(f"\n{n} command(s) across {g} group(s).")
    return "\n".join(lines)


def _add(args: list[str]) -> str:
    if not args:
        return 'usage: run llm-commands add <cmd> [group|"-"] [help words...]'
    cmd = args[0]
    group = args[1] if len(args) > 1 else "-"
    desc = " ".join(args[2:])
    d = _load()
    entry = {"cmd": cmd, "desc": desc}
    if group in ("-", "", "none", "ungrouped"):
        d["ungrouped"] = [c for c in d["ungrouped"] if c["cmd"] != cmd] + [entry]
        where = "ungrouped"
    else:
        d["groups"].setdefault(group, [])
        d["groups"][group] = [c for c in d["groups"][group] if c["cmd"] != cmd] + [entry]
        where = f'group "{group}"'
    _save(d)
    return f"added {cmd} -> {where}"


def _add_group(args: list[str]) -> str:
    if not args:
        return 'usage: run llm-commands add-group "<name>"'
    name = " ".join(args)
    d = _load()
    if name in d["groups"]:
        return f'group "{name}" already exists'
    d["groups"][name] = []
    _save(d)
    return f'created group "{name}"'


def _rm(args: list[str]) -> str:
    if not args:
        return "usage: run llm-commands rm <cmd>"
    cmd = args[0]
    d = _load()
    removed = False
    before = len(d["ungrouped"])
    d["ungrouped"] = [c for c in d["ungrouped"] if c["cmd"] != cmd]
    removed = removed or len(d["ungrouped"]) != before
    for g in d["groups"]:
        b = len(d["groups"][g])
        d["groups"][g] = [c for c in d["groups"][g] if c["cmd"] != cmd]
        removed = removed or len(d["groups"][g]) != b
    _save(d)
    return f"removed {cmd}" if removed else f"{cmd} not found"


class _LlmCommands(Service):
    name = "llm-commands"
    group = "llm"
    desc = "catalog of your Claude/slash commands, grouped (view + register groups or individual commands)"

    def check(self) -> dict:
        n, g = _counts(_load())
        return {"up": True, "detail": f"{n} command(s) in {g} group(s)"}

    def actions(self) -> dict:
        return {
            "list":      ("show the full command catalog, grouped", lambda a: _render(_load())),
            "add":       ('register a command: add <cmd> [group|"-"] [help...]', _add),
            "add-group": ('create an empty group: add-group "<name>"', _add_group),
            "rm":        ("remove a command by name: rm <cmd>", _rm),
        }


SERVICE = _LlmCommands()
