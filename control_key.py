"""Ed25519 control-key for services.py federation (Phase 3).

The LAPTOP (controller) holds the PRIVATE key; each NODE holds only the PUBLIC key. A control command
(remote up/down/run on a node) is SIGNED by the laptop and VERIFIED by the node — so a node executes
control ONLY if it's signed by the laptop's key. Status stays open (no signature). This is app-layer
auth on top of the already-encrypted rps/SSH transport (defense in depth).

SECURITY: the private key is a 32-byte Ed25519 seed, base64, kept in the SOPS vault as env
`SERVICES_CONTROL_KEY` — the USER generates it and adds it (this code never stores or prints it).
The public key is NOT secret: it lives as `servers_control.pub` on each node.

CLI:
  python control_key.py gen     # generate a NEW keypair; prints the SEED (add to vault yourself) + PUBLIC
  python control_key.py pub     # (run under `sops exec-env <vault> ...`) print the PUBLIC key for the vault's seed
"""
from __future__ import annotations
import os, sys, json, base64, time
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

VAULT_ENV = "SERVICES_CONTROL_KEY"                      # base64 32-byte seed, from SOPS vault
HERE = os.path.dirname(os.path.abspath(__file__))
PUBFILE = os.path.join(HERE, "servers_control.pub")
MAX_AGE = 300                                          # signed command must be < 5 min old (replay window)


def _canon(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _priv_from_env():
    seed_b64 = os.environ.get(VAULT_ENV)
    if not seed_b64:
        return None
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(seed_b64))


def pub_from_env() -> str | None:
    priv = _priv_from_env()
    if not priv:
        return None
    raw = priv.public_key().public_bytes_raw()
    return base64.b64encode(raw).decode()


def sign(payload: dict) -> str:
    priv = _priv_from_env()
    if not priv:
        raise RuntimeError(f"no {VAULT_ENV} in env — run under `sops exec-env <vault> ...`")
    return base64.b64encode(priv.sign(_canon(payload))).decode()


def verify(payload: dict, sig_b64: str, pub_b64: str) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64))
        pub.verify(base64.b64decode(sig_b64), _canon(payload))
        return True
    except Exception:
        return False


def load_pub(path: str = PUBFILE) -> str | None:
    try:
        return open(path, encoding="utf-8").read().strip()
    except OSError:
        return None


def make_envelope(payload: dict) -> str:
    """Sign payload and return a base64 envelope {payload,sig} for transport."""
    sig = sign(payload)
    return base64.b64encode(json.dumps({"payload": payload, "sig": sig}).encode()).decode()


def open_envelope(blob: str) -> tuple[dict | None, str]:
    """Verify a base64 envelope against the local PUBFILE + freshness. Returns (payload, reason)."""
    pub = load_pub()
    if not pub:
        return None, f"no {os.path.basename(PUBFILE)} on this node (public key not installed)"
    try:
        env = json.loads(base64.b64decode(blob))
        payload, sig = env["payload"], env["sig"]
    except Exception as e:
        return None, f"bad envelope: {e}"
    if not verify(payload, sig, pub):
        return None, "signature invalid (not signed by the controller key)"
    if abs(int(time.time()) - int(payload.get("ts", 0))) > MAX_AGE:
        return None, "stale command (outside replay window)"
    return payload, "ok"


def _cli_gen():
    priv = Ed25519PrivateKey.generate()
    seed = base64.b64encode(priv.private_bytes_raw()).decode()
    pub = base64.b64encode(priv.public_key().public_bytes_raw()).decode()
    print("=== NEW services.py control keypair ===")
    print(f"PRIVATE seed (add to your SOPS vault as {VAULT_ENV}; do NOT share): {seed}")
    print(f"PUBLIC  key  (install as servers_control.pub on each node; NOT secret): {pub}")


def _cli_pub():
    p = pub_from_env()
    print(p if p else f"no {VAULT_ENV} in env — run under `sops exec-env <vault> python control_key.py pub`")


if __name__ == "__main__":
    {"gen": _cli_gen, "pub": _cli_pub}.get(sys.argv[1] if len(sys.argv) > 1 else "", _cli_gen)()
