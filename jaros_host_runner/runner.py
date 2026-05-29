"""File-system host command runner — the host-side companion to the Jaros OS.

Jaros agents never execute processes themselves; the OS is a pure file-system
control plane. When an agent needs a host command run, it proposes an inert
``host_command`` decision and the Jaros executor writes a request file into the
shared volume's ``host_inbox/``. This runner is the *only* component that
actually executes anything on the host:

    <data-dir>/host_inbox/<id>.json   (request, written by Jaros)
        -> runner executes against a config-driven allowlist
    <data-dir>/host_outbox/<id>.json  (result, read back by the agent)

The runner is deliberately decoupled (no socket, no link back into Jaros) and
fails closed: a binary is executed only if it appears in the configured
allowlist. The allowlist is empty by default, so an unconfigured runner refuses
every command.

Request schema  : {"id": str, "binary": str, "args": [str, ...]}
Response schema : {"id": str, "returncode": int, "stdout": str, "stderr": str}
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

DEFAULT_DATA_DIR = os.environ.get("JAROS_DATA_DIR", ".jaros-data")
DEFAULT_POLL_SECONDS = 0.5


class RunnerConfig:
    """Resolved runner configuration: where to watch and what may run."""

    def __init__(
        self,
        data_dir: Path,
        allowlist: set[str],
        poll_seconds: float = DEFAULT_POLL_SECONDS,
        use_shell: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.allowlist = set(allowlist)
        self.poll_seconds = poll_seconds
        self.use_shell = use_shell

    @property
    def inbox(self) -> Path:
        return self.data_dir / "host_inbox"

    @property
    def outbox(self) -> Path:
        return self.data_dir / "host_outbox"


def load_config(
    config_path: Path | None,
    data_dir: str | None,
    extra_allow: list[str] | None,
) -> RunnerConfig:
    """Build a :class:`RunnerConfig` from an optional JSON file + CLI overrides.

    The allowlist is the union of the config file's ``allowlist`` and any
    ``--allow`` flags. With neither configured the allowlist is empty and the
    runner rejects every command (fail-closed by default).
    """
    file_data: dict = {}
    if config_path is not None and Path(config_path).exists():
        file_data = json.loads(Path(config_path).read_text(encoding="utf-8"))

    allowlist: set[str] = set(file_data.get("allowlist", []))
    if extra_allow:
        allowlist.update(extra_allow)

    resolved_dir = data_dir or file_data.get("data_dir") or DEFAULT_DATA_DIR
    poll = float(file_data.get("poll_seconds", DEFAULT_POLL_SECONDS))
    use_shell = bool(file_data.get("use_shell", False))

    return RunnerConfig(Path(resolved_dir), allowlist, poll, use_shell)


def run_command(cmd_data: dict, config: RunnerConfig) -> dict:
    """Execute one request against the allowlist and capture its result."""
    cmd_id = cmd_data.get("id", "unknown")
    binary = cmd_data.get("binary")
    args = cmd_data.get("args", []) or []

    if not binary or binary not in config.allowlist:
        return {
            "id": cmd_id,
            "returncode": 127,
            "stdout": "",
            "stderr": (
                f"Error: command binary {binary!r} is not in the host runner "
                f"allowlist {sorted(config.allowlist)}."
            ),
        }

    full_cmd = [binary, *args]
    try:
        res = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            shell=config.use_shell,
        )
        return {
            "id": cmd_id,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
        }
    except Exception as exc:  # noqa: BLE001 — report any failure back to the agent
        return {
            "id": cmd_id,
            "returncode": 1,
            "stdout": "",
            "stderr": f"Execution error: {exc}",
        }


def process_once(config: RunnerConfig) -> int:
    """Process every pending request currently in the inbox. Returns count."""
    handled = 0
    for request_path in sorted(config.inbox.glob("*.json")):
        try:
            cmd_data = json.loads(request_path.read_text(encoding="utf-8"))
            cmd_id = cmd_data.get("id", request_path.stem)
            result = run_command(cmd_data, config)

            # Atomic publish: temp file + os.replace into host_outbox/.
            tmp_file = config.outbox / f".tmp-{cmd_id}"
            target_file = config.outbox / f"{cmd_id}.json"
            tmp_file.write_text(
                json.dumps(result, indent=2, sort_keys=True), encoding="utf-8"
            )
            os.replace(tmp_file, target_file)

            request_path.unlink()
            handled += 1
            print(f"[jaros-host-runner] handled {cmd_id}", flush=True)
        except Exception as exc:  # noqa: BLE001 — never let one bad file stop the loop
            print(
                f"[jaros-host-runner] failed {request_path.name}: {exc}",
                flush=True,
            )
    return handled


def serve(config: RunnerConfig) -> None:
    """Poll the inbox forever, executing allowlisted commands."""
    config.inbox.mkdir(parents=True, exist_ok=True)
    config.outbox.mkdir(parents=True, exist_ok=True)

    print("=" * 72, flush=True)
    print("jaros-host-runner active", flush=True)
    print(f"  watching : {config.inbox.resolve()}", flush=True)
    print(f"  allowlist: {sorted(config.allowlist) or '(empty — all denied)'}", flush=True)
    print("  Ctrl+C to stop.", flush=True)
    print("=" * 72, flush=True)

    try:
        while True:
            process_once(config)
            time.sleep(config.poll_seconds)
    except KeyboardInterrupt:
        print("\n[jaros-host-runner] stopped.", flush=True)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jaros-host-runner",
        description="File-system host command runner for the Jaros OS.",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Shared data dir holding host_inbox/ and host_outbox/ "
        "(default: $JAROS_DATA_DIR or .jaros-data).",
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="Path to a JSON config file (default: config.json).",
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="BINARY",
        help="Add a binary to the allowlist (repeatable). Unions with config.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    config = load_config(Path(args.config), args.data_dir, args.allow)
    serve(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
