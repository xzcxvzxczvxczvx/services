#!/usr/bin/env python3
"""Scrape-node resolver — the single source of truth for WHICH remote Windows box
runs the stealth browser / scrapers right now.

Today that box is "node1"; tomorrow it can be a rented Vultr GPU VPS. Pick one with
the env var SCRAPE_NODE (default = nodes.json `_default`, which is "node1"). Every
remote-touching tool (rps.py, the claudemem browser clerk launcher,
google_stealth/_remote_registry, the show orchestrator via the clerk) resolves the
active node through this module, so switching the whole stack is one env var.

HARD REQUIREMENT: with SCRAPE_NODE unset the behaviour must be byte-for-byte what it
was before nodes.json existed. For the node1 node the ssh hosts/user match rps.py's
built-in defaults, and apply_rps_env() only sets env vars that are not already set —
so an unset SCRAPE_NODE is a pure no-op.

Importable:
    import sys; sys.path.insert(0, r"C:/.grey/services")
    try:
        import nodes
        nodes.apply_rps_env()          # BEFORE `import rps`
        N = nodes.current()            # dict: name, ssh_host, user, work_dir, python, ...
        px = nodes.proxy_config()      # dict: enabled, country, bypass[], block_resources[]
    except Exception:
        nodes = None                   # fall back to legacy hardcoded node1 behaviour
"""
from __future__ import annotations
import os, json, functools

_HERE = os.path.dirname(os.path.abspath(__file__))
NODES_JSON = os.path.join(_HERE, "nodes.json")


@functools.lru_cache(maxsize=1)
def _load() -> dict:
    with open(NODES_JSON, encoding="utf-8") as f:
        return json.load(f)


def reload() -> dict:
    _load.cache_clear()
    return _load()


def name() -> str:
    """Active node name: $SCRAPE_NODE or nodes.json `_default` (node1)."""
    env = os.environ.get("SCRAPE_NODE", "").strip()
    return env or _load().get("_default", "node1")


def all_nodes() -> dict:
    return _load().get("nodes", {})


def get(node_name: str) -> dict:
    nodes = all_nodes()
    if node_name not in nodes:
        raise KeyError(f"nodes.json has no node {node_name!r}; known: {', '.join(nodes)}")
    d = dict(nodes[node_name])
    d["name"] = node_name
    return d


def current() -> dict:
    """The active node dict (with `name`). Raises if it is a placeholder (no ssh_host)."""
    n = name()
    d = get(n)
    if not d.get("ssh_host"):
        raise RuntimeError(
            f"scrape node {n!r} is not provisioned yet (ssh_host is empty). "
            f"Run vultr_setup.py to create + register it, or set SCRAPE_NODE=node1."
        )
    return d


def proxy_config() -> dict:
    return dict(_load().get("proxy", {}))


def apply_rps_env() -> dict | None:
    """Set RPS_* env from the active node WITHOUT clobbering anything already set.
    Call this before `import rps`. Returns the node dict (or None for a bare/unprovisioned
    node, in which case rps keeps its own built-in node1 defaults)."""
    try:
        n = name()
        d = get(n)
    except Exception:
        return None
    host = d.get("ssh_host")
    if not host:
        return None  # placeholder node: leave rps on its defaults
    os.environ.setdefault("RPS_USER", d.get("user", "user"))
    hosts = d.get("ssh_hosts") or [host]
    # IMPORTANT: for a probe node (node1) we pass ONLY the ORDERED candidate list via RPS_IPS
    # and do NOT pin RPS_IP -- pinning RPS_IP would prepend it and make the LAST candidate the
    # fallback, which for node1 must stay the tailnet IP (reachable anywhere). This keeps rps's
    # default candidate order byte-for-byte identical to pre-nodes.json behaviour.
    os.environ.setdefault("RPS_IPS", ",".join(hosts))
    if d.get("noprobe"):
        # single-host node (e.g. Vultr public IP): pin it and skip probing.
        os.environ.setdefault("RPS_IP", host)
        os.environ.setdefault("RPS_NOPROBE", "1")
    return d


def write_node(node_name: str, fields: dict) -> None:
    """Persist/merge a node definition into nodes.json (used by vultr_setup.py)."""
    data = _load()
    data.setdefault("nodes", {}).setdefault(node_name, {})
    data["nodes"][node_name].update(fields)
    with open(NODES_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    _load.cache_clear()


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "current":
        print(json.dumps(current(), indent=2))
    elif len(sys.argv) > 1 and sys.argv[1] == "proxy":
        print(json.dumps(proxy_config(), indent=2))
    else:
        print("active node:", name())
        print("known nodes:", ", ".join(all_nodes()))
