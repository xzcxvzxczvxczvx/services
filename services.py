#!/usr/bin/env python3
"""services.py — a per-machine control plane for always-on services (the "proxmox for our things").

Each machine runs its OWN services.py. A service is one always-on thing (the cockpit daemon, the
stealth browser, a VM, a tunnel) defined by a `svc/<name>.py` file (drop one in -> auto-discovered).
One machine's services.py can FEDERATE to another's: `status --all` runs each peer's services.py over
its transport (node1 via rps.py) and merges the view. So `services.py status --all` on the laptop shows
the laptop's services AND node1's in one table.

Commands:
  services.py list                 # the services defined on THIS machine
  services.py status [--all] [--json]   # health of local services (+ peers with --all)
  services.py up <name>            # ensure a service is running (start/restart)
  services.py down <name>          # stop a service
  services.py restart <name>       # stop then start (down -> wait -> up)
  services.py docs <name>          # full how-to for one service (usage, autostart, actions)
  services.py startup [enable|disable <name>]   # view/toggle which services run at logon/boot
Extend: add a machine -> put services.py + svc/ on it; add a peer -> edit peers.json.
"""
from __future__ import annotations
import sys, os, json, argparse, importlib.util, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SVC_DIR = os.path.join(HERE, "svc")
MODULES_DIR = os.path.join(HERE, "modules")
PEERS_FILE = os.path.join(HERE, "peers.json")
os.environ.setdefault("SERVICES_ROOT", HERE)   # modules resolve config/state via this, not __file__


def _this_node() -> str:
    """This machine's node identity — env SERVICES_NODE, else node.txt at the root, else 'laptop'."""
    n = os.environ.get("SERVICES_NODE")
    if n:
        return n.strip()
    try:
        return open(os.path.join(HERE, "node.txt"), encoding="utf-8").read().strip() or "laptop"
    except OSError:
        return "laptop"


THIS_NODE = _this_node()
sys.path.insert(0, SVC_DIR)     # so svc/module code can `from base import Service`
sys.path.insert(0, HERE)        # so modules can `import control_key` etc. (framework top-level)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _register(mod, out: dict) -> None:
    svcs = list(mod.SERVICES) if hasattr(mod, "SERVICES") else ([mod.SERVICE] if hasattr(mod, "SERVICE") else [])
    for s in svcs:
        # AUTO port guard: a newly added service whose port is already claimed by another loaded
        # service is registered as a load ERROR (shows in status, can't be started) instead.
        p = getattr(s, "port", None)
        clash = next((n for n, o in out.items() if p and not isinstance(o, Exception)
                      and getattr(o, "port", None) == p and n != s.name), None)
        out[s.name] = RuntimeError(f"port {p} already used by '{clash}' - pick another "
                                   f"(services.py ports free)") if clash else s


def _load_py(path: str, out: dict) -> None:
    fn = os.path.basename(path)
    try:
        spec = importlib.util.spec_from_file_location(fn[:-3], path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _register(mod, out)
    except Exception as e:
        out[f"(broken:{fn})"] = e


def module_dirs() -> list:
    """Every module folder = modules/<name>/ containing a module.toml (the convention that marks it)."""
    out = []
    if os.path.isdir(MODULES_DIR):
        for name in sorted(os.listdir(MODULES_DIR)):
            d = os.path.join(MODULES_DIR, name)
            if os.path.isdir(d) and os.path.exists(os.path.join(d, "module.toml")):
                out.append(d)
    return out


def load_services() -> dict:
    """Auto-discover services from (1) legacy flat svc/<name>.py and (2) modules/<name>/ folders
    (a module = a folder with module.toml + code exporting SERVICE/SERVICES). Add a file/folder, it
    appears — no registry edit. A module is infrastructure BY CONVENTION (the manifest), nothing more."""
    out = {}
    if os.path.isdir(SVC_DIR):
        for fn in sorted(os.listdir(SVC_DIR)):
            if fn.endswith(".py") and not fn.startswith("_") and fn != "base.py":
                _load_py(os.path.join(SVC_DIR, fn), out)
    for d in module_dirs():
        nodes = read_manifest(d).get("nodes", ["*"])
        if "*" not in nodes and THIS_NODE not in nodes:
            continue                     # module not meant for this machine — don't load/run it here
        if d not in sys.path:
            sys.path.insert(0, d)       # so a module's own helpers (_*.py) import locally
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".py") and not fn.startswith("_"):
                _load_py(os.path.join(d, fn), out)
    return out


def load_peers() -> dict:
    try:
        d = json.load(open(PEERS_FILE, encoding="utf-8"))
        return {k: v for k, v in d.items() if not k.startswith("_")}
    except Exception:
        return {}


def local_status() -> list:
    rows = []
    for name, s in load_services().items():
        if isinstance(s, Exception):
            rows.append({"machine": "local", "service": name, "up": False,
                         "detail": f"load error: {str(s)[:80]}"})
            continue
        try:
            c = s.check()
        except Exception as e:
            c = {"up": False, "detail": f"check error: {str(e)[:80]}"}
        rows.append({"machine": "local", "service": name, "up": bool(c.get("up")),
                     "detail": c.get("detail", ""), "desc": getattr(s, "desc", ""),
                     "group": getattr(s, "group", ""), "port": getattr(s, "port", None),
                     "db": getattr(s, "db", None)})
    return rows


def peer_status(peer: str, cfg: dict) -> list:
    """Run the peer's services.py over its transport and merge (federation)."""
    try:
        r = subprocess.run(cfg["transport"], shell=True, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=cfg.get("timeout", 90))
        line = next((l for l in (r.stdout or "").splitlines() if l.strip().startswith("[")), None)
        rows = json.loads(line) if line else []
        for row in rows:
            row["machine"] = peer      # stamp with the peer name regardless of what it reported
        return rows or [{"machine": peer, "service": "(no services)", "up": True, "detail": ""}]
    except Exception as e:
        return [{"machine": peer, "service": "(peer)", "up": False,
                 "detail": f"unreachable: {str(e)[:90]}"}]


def cmd_list(a):
    for name, s in load_services().items():
        desc = getattr(s, "desc", "") if not isinstance(s, Exception) else str(s)[:60]
        print(f"  {name:<18} {desc}")


def cmd_status(a):
    rows = local_status()
    if getattr(a, "all", False):
        for peer, cfg in load_peers().items():
            rows += peer_status(peer, cfg)
    if getattr(a, "json", False):
        print(json.dumps(rows))          # single JSON line -> parseable by a federating parent
        return
    # group by the service's `group` attribute (ungrouped -> [general], shown first).
    from collections import OrderedDict
    buckets = OrderedDict()
    for r in rows:
        buckets.setdefault(r.get("group") or "general", []).append(r)
    order = (["general"] if "general" in buckets else []) + [g for g in buckets if g != "general"]
    print(f"{'  MACHINE':<12} {'SERVICE':<18} {'STATE':<6} DETAIL")
    for g in order:
        print(f"[{g}]")
        for r in buckets[g]:
            print(f"  {r['machine']:<10} {r['service']:<18} {'UP' if r['up'] else 'DOWN':<6} {r.get('detail','')}")
    seen = {}
    for r in rows:
        if r.get("port"): seen.setdefault(int(r["port"]), []).append(f"{r['machine']}/{r['service']}")
    for p, o in sorted(seen.items()):
        if len(o) > 1:
            print(f"!! PORT COLLISION :{p} -> {', '.join(o)}  (each port must belong to ONE service; "
                  f"`services.py ports free` for a new one)")


# ---- port registry / collision guard ------------------------------------------------------------
# Every node's ports share ONE namespace on this laptop (node1 ports are forwarded to localhost), so a
# port may belong to exactly one service across the whole federation. `ports` audits it; `up` refuses
# to start a service whose port is held by some other process; `ports check/free` before adding one.
def _listeners() -> dict:
    """port -> pid for local LISTENING TCP sockets (netstat; no psutil dependency)."""
    out = {}
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                           timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for ln in r.stdout.splitlines():
            p = ln.split()
            if len(p) >= 5 and p[3] == "LISTENING":
                try: out.setdefault(int(p[1].rsplit(":", 1)[1]), int(p[4]))
                except ValueError: pass
    except Exception:
        pass
    return out


def _proc_cmd(pid: int) -> str:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
                           capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or "").strip()
    except Exception:
        return ""


def port_registry(all_nodes: bool = True) -> dict:
    """port -> [(machine, service)] for every registered service that declares a port."""
    rows = local_status()
    if all_nodes:
        for peer, cfg in load_peers().items():
            rows += peer_status(peer, cfg)
    reg = {}
    for r in rows:
        if r.get("port"):
            reg.setdefault(int(r["port"]), []).append((r["machine"], r["service"]))
    return reg


def cmd_ports(a):
    reg = port_registry(not a.local)
    if a.action == "check":
        port = int(a.port); owners = reg.get(port, []); pid = _listeners().get(port)
        bad = False
        if owners:
            print(f"port {port} is REGISTERED to: " + ", ".join(f"{m}/{s}" for m, s in owners)); bad = True
        if pid:
            print(f"port {port} is IN USE locally by pid {pid}: {_proc_cmd(pid)[:160]}"); bad = True
        print(f"port {port} is free" if not bad else "-> pick another: services.py ports free")
        sys.exit(1 if bad else 0)
    if a.action == "free":
        lis = _listeners(); p = int(a.port or 8040)
        while p in reg or p in lis: p += 1
        print(p); return
    lis = _listeners(); dups = {p: o for p, o in reg.items() if len(o) > 1}
    for p in sorted(reg):
        tag = "  <-- COLLISION" if p in dups else ""
        print(f"  {p:<6} " + ", ".join(f"{m}/{s}" for m, s in reg[p]) + tag)
    rogue = {p: pid for p, pid in lis.items() if 8000 <= p < 10000 and p not in reg}
    if rogue:
        print("unregistered local listeners in 8000-9999 (could block a future service):")
        for p, pid in sorted(rogue.items()):
            print(f"  {p:<6} pid {pid}: {_proc_cmd(pid)[:120]}")
    print(f"{len(dups)} registry collision(s)" if dups else "no registry collisions")
    if dups: sys.exit(1)


def cmd_up(a):
    s = load_services().get(a.name)
    if not s or isinstance(s, Exception):
        print(f"no service '{a.name}'"); return
    port = getattr(s, "port", None)
    if port:
        others = [f"{m}/{n}" for m, n in port_registry(all_nodes=False).get(int(port), []) if n != a.name]
        if others:
            print(f"REFUSING: port {port} is also registered to {', '.join(others)} — fix the collision first"); return
        try: already = bool(s.check().get("up"))
        except Exception: already = False
        pid = _listeners().get(int(port))
        if pid and not already:
            print(f"REFUSING: port {port} is held by pid {pid} ({_proc_cmd(pid)[:120]}), not by '{a.name}'.\n"
                  f"Stop that process or move one of them (services.py ports free)."); return
    print(s.up())


def cmd_down(a):
    s = load_services().get(a.name)
    if not s or isinstance(s, Exception):
        print(f"no service '{a.name}'"); return
    print(s.down())


def cmd_restart(a):
    """Stop then start a service: down -> wait for it to actually stop -> up. Works for any service;
    for the daemon this is the clean way to supersede a wedged one (the singleton guard blocks a bare
    second `up`, so you must stop the old one first)."""
    import time
    s = load_services().get(a.name)
    if not s or isinstance(s, Exception):
        print(f"no service '{a.name}'"); return
    print("down: " + s.down())
    for _ in range(20):                      # up to ~10s for it to actually stop
        try:
            if not s.check().get("up"):
                break
        except Exception:
            break
        time.sleep(0.5)
    still = False
    try:
        still = s.check().get("up")
    except Exception:
        pass
    if still:
        print(f"warning: '{a.name}' still reports UP after stop wait — not restarting "
              f"(would double-start). Investigate, or force per that service.")
        return
    print("up: " + s.up())


RPS_PY = r"C:\Users\you\e\set3\sniper\code\stealth\re\rps.py"
VAULT = r"C:\Users\you\.grey\secrets.enc.yaml"


def peer_exec(cfg: dict, remote_cmd: str, timeout: int = 90) -> str:
    """Run remote_cmd on a peer node over rps (RPS_USER/RPS_IP for non-default nodes like node2)."""
    env = dict(os.environ)
    if cfg.get("user"):
        env["RPS_USER"] = cfg["user"]
    if cfg.get("ip"):
        env["RPS_IP"] = cfg["ip"]
    try:
        r = subprocess.run([sys.executable, RPS_PY, "-c", remote_cmd], env=env,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return f"peer_exec error: {e}"


def cmd_control(a):
    """Laptop -> node SIGNED control: up/down/run a service on a remote node. The command is signed
    with the Ed25519 private key (SOPS-vaulted); the node verifies it against its public key before
    executing. If the key isn't in env, re-exec under `sops exec-env <vault>` to inject it."""
    import base64, time
    cfg = load_peers().get(a.node)
    if not cfg:
        print(f"unknown node '{a.node}' (add it to peers.json)"); return
    if not cfg.get("remote_services_py"):
        print(f"node '{a.node}' has no remote_services_py in peers.json"); return
    # need the private key in env — self-wrap under sops exec-env if absent
    if not os.environ.get("SERVICES_CONTROL_KEY"):
        # re-exec under sops exec-env to inject the key. Use bare `python` + the no-space services.py
        # abspath so no quoting is needed (sys.executable's path has spaces and mangles through cmd).
        inner = subprocess.list2cmdline(["python", os.path.abspath(sys.argv[0])] + sys.argv[1:])
        print("(injecting control key via sops vault...)")
        subprocess.run(["sops", "exec-env", VAULT, inner])
        return
    import control_key
    payload = {"verb": a.verb, "svc": a.svc, "action": getattr(a, "action", None),
               "args": getattr(a, "args", None) or [],
               "ts": int(time.time()), "nonce": base64.b64encode(os.urandom(9)).decode()}
    try:
        blob = control_key.make_envelope(payload)
    except Exception as e:
        print(f"sign failed: {e}"); return
    remote = f"python {cfg['remote_services_py']} control-exec {blob}"
    print(f"-> [{a.node}] control {a.verb} {a.svc}"
          + (f" {a.action}" if getattr(a, 'action', None) else "") + " ...")
    print(peer_exec(cfg, remote))


def cmd_control_exec(a):
    """NODE side: verify a signed control envelope against this node's public key, then execute it
    locally. Rejects anything not signed by the controller key. Status stays open (unsigned)."""
    import control_key
    payload, why = control_key.open_envelope(a.blob)
    if not payload:
        print(f"control REJECTED: {why}"); return
    svc = load_services().get(payload.get("svc"))
    if not svc or isinstance(svc, Exception):
        print(f"no service '{payload.get('svc')}'"); return
    verb = payload.get("verb")
    if verb == "up":
        print(svc.up())
    elif verb == "down":
        print(svc.down())
    elif verb == "run":
        acts = svc.actions()
        act = payload.get("action")
        if act in acts:
            print(acts[act][1](payload.get("args") or []))
        else:
            print(f"no action '{act}' on {payload.get('svc')} (have: {', '.join(acts) or 'none'})")
    else:
        print(f"unknown verb '{verb}'")


FRAMEWORK_FILES = ["services.py", "base.py", "control_key.py", "tailnet_forward_range.py"]


def read_manifest(mod_dir: str) -> dict:
    try:
        import tomllib
        with open(os.path.join(mod_dir, "module.toml"), "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def local_modules() -> dict:
    """name -> {manifest, dir} for every module in modules/."""
    out = {}
    for d in module_dirs():
        m = read_manifest(d)
        out[m.get("name", os.path.basename(d))] = {"manifest": m, "dir": d}
    return out


def _node_dir(cfg: dict) -> str:
    return os.path.dirname(cfg["remote_services_py"]).replace("\\", "/")


def peer_put(cfg: dict, local: str, remote: str) -> bool:
    env = dict(os.environ)
    if cfg.get("user"):
        env["RPS_USER"] = cfg["user"]
    if cfg.get("ip"):
        env["RPS_IP"] = cfg["ip"]
    try:
        r = subprocess.run([sys.executable, RPS_PY, "--put", local, remote], env=env,
                           capture_output=True, text=True, timeout=120)
        return r.returncode == 0
    except Exception:
        return False


def _push_module(cfg: dict, name: str, node: str = "") -> str:
    src = os.path.join(MODULES_DIR, name)
    if not os.path.isdir(src):
        return f"no local module '{name}'"
    remote = f"{_node_dir(cfg)}/modules/{name}"
    peer_exec(cfg, f"New-Item -ItemType Directory -Force '{remote.replace('/', chr(92))}' | Out-Null", 40)
    ok = all(peer_put(cfg, os.path.join(src, f), f"{remote}/{f}")
             for f in os.listdir(src) if os.path.isfile(os.path.join(src, f)))
    # ship any framework files the module needs
    for need in read_manifest(src).get("needs", []):
        fp = os.path.join(HERE, need)
        if os.path.exists(fp):
            peer_put(cfg, fp, f"{_node_dir(cfg)}/{need}")
    dest = f" -> {node}" if node else ""
    return f"pushed module '{name}'{dest}" if ok else f"push of '{name}'{dest} had errors"


def cmd_deploy(a):
    """Push the FRAMEWORK + selected modules to a node — keeps every node on ONE framework, its own
    modules. `deploy <node> --with servers,foo`. Modules tagged for the node (or nodes=['*']) go too."""
    cfg = load_peers().get(a.node)
    if not cfg or not cfg.get("remote_services_py"):
        print(f"node '{a.node}' not in peers.json (or missing remote_services_py)"); return
    nd = _node_dir(cfg)
    print(f"-> deploying framework to {a.node} ({nd}) ...")
    for f in FRAMEWORK_FILES:
        fp = os.path.join(HERE, f)
        if os.path.exists(fp):
            print(f"  framework {f}: {'ok' if peer_put(cfg, fp, f'{nd}/{f}') else 'FAILED'}")
    # stamp the node's identity so it loads its own node-tagged modules
    import tempfile
    nf = os.path.join(tempfile.gettempdir(), "node.txt")
    open(nf, "w", encoding="utf-8").write(a.node)
    peer_put(cfg, nf, f"{nd}/node.txt")
    # modules: node-specific ones (this node in nodes[]) ALWAYS go; default/* only via --with.
    want = set(x.strip() for x in (a.with_modules or "").split(",") if x.strip())
    for name, info in local_modules().items():
        nodes = info["manifest"].get("nodes") or []
        if name in want or a.node in nodes:
            print(f"  module {name}: {_push_module(cfg, name, a.node)}")
    print("done. run `services.py status --all` to see the node.")


def cmd_module(a):
    """Module ops: list | push <name> <node> | import <name> <node> | move <name> <from> <to>."""
    sub = a.action
    peers = load_peers()
    if sub == "list":
        print(f"{'MODULE':<16} {'KIND':<9} {'DEFAULT':<8} NODES        DESC")
        for name, info in local_modules().items():
            m = info["manifest"]
            print(f"{name:<16} {m.get('kind',''):<9} {str(m.get('default',False)):<8} "
                  f"{','.join(m.get('nodes',[])):<12} {m.get('desc','')}")
        return
    if sub == "push":
        cfg = peers.get(a.node)
        if not cfg:
            print(f"unknown node '{a.node}'"); return
        print(_push_module(cfg, a.name, a.node))
        return
    if sub == "import":
        cfg = peers.get(a.node)
        if not cfg:
            print(f"unknown node '{a.node}'"); return
        remote = f"{_node_dir(cfg)}/modules/{a.name}"
        dest = os.path.join(MODULES_DIR, a.name)
        os.makedirs(dest, exist_ok=True)
        # list remote files, get each
        listing = peer_exec(cfg, f"Get-ChildItem '{remote.replace('/', chr(92))}' -File | "
                            "Select-Object -Expand Name", 60)
        files = [x.strip() for x in listing.splitlines() if x.strip().endswith((".py", ".toml"))]
        if not files:
            print(f"no module '{a.name}' on {a.node} (or unreachable)"); return
        env = dict(os.environ)
        if cfg.get("user"): env["RPS_USER"] = cfg["user"]
        if cfg.get("ip"): env["RPS_IP"] = cfg["ip"]
        for f in files:
            subprocess.run([sys.executable, RPS_PY, "--get", f"{remote}/{f}", os.path.join(dest, f)],
                           env=env, capture_output=True, timeout=120)
        print(f"imported module '{a.name}' from {a.node} -> modules/{a.name} ({len(files)} files)")
        return
    if sub == "move":
        # a.node = FROM, a.to = TO. import from source, push to dest, remove from source.
        print("move: importing from source...")
        cmd_module(type("x", (), {"action": "import", "name": a.name, "node": a.node})())
        cfg_to = peers.get(a.to)
        if cfg_to:
            print(_push_module(cfg_to, a.name, a.to))
        cfg_from = peers.get(a.node)
        if cfg_from:
            rem = f"{_node_dir(cfg_from)}/modules/{a.name}"
            peer_exec(cfg_from, f"Remove-Item -Recurse -Force '{rem.replace('/', chr(92))}'", 40)
            print(f"removed '{a.name}' from {a.node}")
        return
    print(f"unknown module action '{sub}'")


def cmd_actions(a):
    s = load_services().get(a.service)
    if not s or isinstance(s, Exception):
        print(f"no service '{a.service}'"); return
    acts = s.actions()
    if not acts:
        print(f"  {a.service}: only up/down/check (no extra actions)"); return
    for name, (help_, _fn) in acts.items():
        print(f"  {name:<14} {help_}")


def cmd_directory(a):
    """Full catalog: every service on this machine, its description, and its extra commands."""
    svcs = load_services()
    print(f"SERVICE DIRECTORY — {len(svcs)} services on this machine")
    print("control: services.py up|down|status <svc>   ·   actions: services.py run <svc> <action> [args]\n")
    for name, s in svcs.items():
        if isinstance(s, Exception):
            print(f"* {name}\n    (failed to load: {str(s)[:70]})\n"); continue
        print(f"* {name} - {getattr(s, 'desc', '')}")
        try:
            acts = s.actions()
        except Exception:
            acts = {}
        if acts:
            for an, (help_, _fn) in acts.items():
                print(f"    run {name} {an:<13} {help_}")
        else:
            print("    (up / down / status only)")
        print()


def cmd_docs(a):
    """Full how-to for ONE service: description, control verbs, autostart, and every action."""
    s = load_services().get(a.service)
    if not s or isinstance(s, Exception):
        print(f"no service '{a.service}'"); return
    print(f"{s.name} - {getattr(s, 'desc', '')}\n")
    try:
        c = s.check()
        print(f"  status : {'UP' if c.get('up') else 'DOWN'}  ({c.get('detail','')})")
    except Exception as e:
        print(f"  status : (check failed: {e})")
    db = getattr(s, "db", None)
    if db:
        for d in (db if isinstance(db, (list, tuple)) else [db]):
            print(f"  data   : {d}")
    port = getattr(s, "port", None)
    if port:
        print(f"  port   : {port}")
    print("  control:")
    print(f"    services.py up {s.name}       # ensure running")
    print(f"    services.py down {s.name}     # stop")
    print(f"    services.py status            # health (this + all services)")
    try:
        au = s.autostart()
    except Exception:
        au = None
    if au is not None:
        state = "ENABLED" if au.get("enabled") else "DISABLED"
        print(f"  autostart: {state} via {au.get('mechanism','?')}  ({au.get('detail','')})")
        print(f"    services.py startup enable {s.name}")
        print(f"    services.py startup disable {s.name}")
    else:
        print("  autostart: not managed (up/down controls the live process only)")
    try:
        acts = s.actions()
    except Exception:
        acts = {}
    if acts:
        print("  actions:")
        for an, (help_, _fn) in acts.items():
            print(f"    services.py run {s.name} {an:<13} {help_}")
    print()


def cmd_startup(a):
    """View or toggle which services run at Windows logon/boot."""
    svcs = load_services()
    if a.action in ("enable", "disable"):
        s = svcs.get(a.service)
        if not s or isinstance(s, Exception):
            print(f"no service '{a.service}'"); return
        if s.autostart() is None:
            print(f"{a.service}: does not manage autostart"); return
        print(s.autostart_set(a.action == "enable"))
        return
    # list (default): only services that manage autostart
    print(f"{'SERVICE':<20} {'AUTOSTART':<9} {'MECHANISM':<15} DETAIL")
    any_managed = False
    for name, s in svcs.items():
        if isinstance(s, Exception):
            continue
        try:
            au = s.autostart()
        except Exception:
            au = None
        if au is None:
            continue
        any_managed = True
        state = "ENABLED" if au.get("enabled") else "DISABLED"
        print(f"{name:<20} {state:<9} {au.get('mechanism','?'):<15} {au.get('detail','')}")
    if not any_managed:
        print("(no services manage autostart)")
    print("\ntoggle: services.py startup enable|disable <service>")


def cmd_run(a):
    """Dispatch a service-specific action: services.py run <svc> <action> [args...]."""
    s = load_services().get(a.service)
    if not s or isinstance(s, Exception):
        print(f"no service '{a.service}'"); return
    acts = s.actions()
    if a.action not in acts:
        avail = ", ".join(acts) or "(none)"
        print(f"no action '{a.action}' on {a.service}. available: {avail}"); return
    _help, fn = acts[a.action]
    try:
        print(fn(a.args))
    except Exception as e:
        print(f"action error: {e}")


# base is importable now (SVC_DIR on path) — used only for isinstance checks above via Exception
from base import Service  # noqa: E402


def main():
    p = argparse.ArgumentParser(prog="services")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    st = sub.add_parser("status"); st.add_argument("--all", action="store_true")
    st.add_argument("--json", action="store_true"); st.set_defaults(fn=cmd_status)
    u = sub.add_parser("up"); u.add_argument("name"); u.set_defaults(fn=cmd_up)
    d = sub.add_parser("down"); d.add_argument("name"); d.set_defaults(fn=cmd_down)
    rs = sub.add_parser("restart", help="stop then start a service (down -> wait -> up)")
    rs.add_argument("name"); rs.set_defaults(fn=cmd_restart)
    ct = sub.add_parser("control", help="SIGNED remote control of a node's service (up/down/run)")
    ct.add_argument("node"); ct.add_argument("verb", choices=["up", "down", "run"])
    ct.add_argument("svc"); ct.add_argument("action", nargs="?")
    ct.add_argument("args", nargs=argparse.REMAINDER); ct.set_defaults(fn=cmd_control)
    cx = sub.add_parser("control-exec", help="(node side) verify+execute a signed control envelope")
    cx.add_argument("blob"); cx.set_defaults(fn=cmd_control_exec)
    dp = sub.add_parser("deploy", help="push the framework + selected modules to a node")
    dp.add_argument("node"); dp.add_argument("--with", dest="with_modules", default="",
                    help="comma-list of extra modules to bundle (defaults auto-included)")
    dp.set_defaults(fn=cmd_deploy)
    md = sub.add_parser("module", help="modules: list | push <name> <node> | import <name> <node> | move <name> <from> <to>")
    md.add_argument("action", choices=["list", "push", "import", "move"])
    md.add_argument("name", nargs="?"); md.add_argument("node", nargs="?")
    md.add_argument("to", nargs="?"); md.set_defaults(fn=cmd_module)
    ac = sub.add_parser("actions", help="list a service's extra commands")
    ac.add_argument("service"); ac.set_defaults(fn=cmd_actions)
    sub.add_parser("directory", aliases=["dir"],
                   help="full catalog: every service + its commands").set_defaults(fn=cmd_directory)
    dc = sub.add_parser("docs", help="full how-to for one service (usage, autostart, actions)")
    dc.add_argument("service"); dc.set_defaults(fn=cmd_docs)
    su = sub.add_parser("startup", help="view/toggle which services run at logon/boot")
    su.add_argument("action", nargs="?", default="list", choices=["list", "enable", "disable"])
    su.add_argument("service", nargs="?"); su.set_defaults(fn=cmd_startup)
    po = sub.add_parser("ports", help="port registry: list (flags collisions) | check <port> | free [start]")
    po.add_argument("action", nargs="?", default="list", choices=["list", "check", "free"])
    po.add_argument("port", nargs="?"); po.add_argument("--local", action="store_true",
                    help="only this machine's services (skip peers)")
    po.set_defaults(fn=cmd_ports)
    rn = sub.add_parser("run", help="run a service-specific action: run <svc> <action> [args...]")
    rn.add_argument("service"); rn.add_argument("action")
    rn.add_argument("args", nargs=argparse.REMAINDER); rn.set_defaults(fn=cmd_run)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
