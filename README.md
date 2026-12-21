# services — a tiny per-machine control plane

A "proxmox for your always-on things": one CLI to see what's running and to start/stop/restart each
persistent service on a machine, with status federated across nodes.

- `status [--all]` — what's up/down here (and on peer nodes).
- `up|down|restart NAME` — ensure / stop / bounce a service.
- `directory` — live catalog of every registered service and its actions.

Add a service by dropping a `svc/<name>.py` that exports a descriptor; add a machine by putting
`services.py` on it and registering it as a peer. `status --all` federates over a signed remote-control
transport (Ed25519: controller signs, nodes verify against a public key).

This repo is the core framework plus a few example `svc/*` modules. Host-specific service definitions
and node addresses are not included.
