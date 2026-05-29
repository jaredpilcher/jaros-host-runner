# jaros-host-runner

The host-side command runner companion for the [Jaros OS](../jaros).

Jaros is a pure **file-system control plane**: its agents never execute
processes, and the OS opens no socket. When an agent needs a command run on the
host, it proposes an inert `host_command` decision; the Jaros executor writes a
request file into the shared volume's `host_inbox/`. **This runner is the only
component that actually executes anything on the host**, which keeps execution
decoupled from — and outside — the Jaros node.

```
 Jaros agent ── host_command (data) ──► [Jaros gate/executor]
                                              │ writes
                                              ▼
                            <data-dir>/host_inbox/<id>.json
                                              │ polled by
                                              ▼
                         jaros-host-runner (allowlist + subprocess)
                                              │ atomically writes
                                              ▼
                            <data-dir>/host_outbox/<id>.json
                                              │ read back by
                                              ▼
                                        Jaros agent
```

## Protocol

**Request** — `<data-dir>/host_inbox/<id>.json`:

```json
{ "id": "job-git-status-1", "binary": "git", "args": ["status", "--short"] }
```

**Response** — `<data-dir>/host_outbox/<id>.json` (written atomically via a temp
file + `os.replace`):

```json
{ "id": "job-git-status-1", "returncode": 0, "stdout": "...", "stderr": "" }
```

The runner deletes the inbox request once handled. A malformed request never
stops the loop — it is logged and skipped.

## Safety model (fail-closed)

A binary is executed **only if it is in the configured allowlist**. The
allowlist is **empty by default**, so an unconfigured runner refuses every
command (`returncode: 127`). Configure it explicitly:

```jsonc
// config.json
{
  "data_dir": ".jaros-data",
  "poll_seconds": 0.5,
  "use_shell": false,
  "allowlist": ["git", "pytest", "python"]
}
```

`use_shell` defaults to `false` (commands run as an argv list, no shell
interpretation). Leave it off unless you specifically need shell builtins.

## Usage

```bash
# Run with a config file (copy config.example.json -> config.json first)
python -m jaros_host_runner --config config.json

# Or point at a shared data dir and allow binaries inline
python -m jaros_host_runner --data-dir /shared/.jaros-data --allow git --allow pytest

# Installed entry point (after `pip install -e .`)
jaros-host-runner --config config.json
```

Point `--data-dir` at the **same** directory Jaros uses as its shared volume
(`JAROS_DATA_DIR`, e.g. `.jaros-data`) so the inbox/outbox are shared.

## Why a separate repo?

Keeping the runner out of Jaros core preserves the Jaros architectural
guarantees: Jaros ships **no** host-execution code, so its structural checks
(no listening socket, no agent-to-agent channel) hold, and the trust boundary
for "what may run on this host" lives in one small, auditable place that an
operator owns.
