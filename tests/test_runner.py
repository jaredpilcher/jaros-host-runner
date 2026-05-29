"""Tests for the file-system host command runner."""

import json
import sys
from pathlib import Path

import pytest

from jaros_host_runner.runner import (
    RunnerConfig,
    load_config,
    process_once,
    run_command,
)


def _cfg(tmp_path: Path, allowlist) -> RunnerConfig:
    cfg = RunnerConfig(tmp_path, allowlist=set(allowlist))
    cfg.inbox.mkdir(parents=True, exist_ok=True)
    cfg.outbox.mkdir(parents=True, exist_ok=True)
    return cfg


def test_allowlisted_binary_runs(tmp_path):
    cfg = _cfg(tmp_path, {sys.executable})
    result = run_command(
        {"id": "x", "binary": sys.executable, "args": ["-c", "print('hi')"]}, cfg
    )
    assert result["returncode"] == 0
    assert "hi" in result["stdout"]


def test_unlisted_binary_is_denied(tmp_path):
    cfg = _cfg(tmp_path, set())  # empty allowlist => fail closed
    result = run_command({"id": "x", "binary": "rm", "args": ["-rf", "/"]}, cfg)
    assert result["returncode"] == 127
    assert "allowlist" in result["stderr"]


def test_missing_binary_is_denied(tmp_path):
    cfg = _cfg(tmp_path, {"git"})
    result = run_command({"id": "x", "args": []}, cfg)
    assert result["returncode"] == 127


def test_process_once_consumes_inbox_and_writes_outbox(tmp_path):
    cfg = _cfg(tmp_path, {sys.executable})
    (cfg.inbox / "job1.json").write_text(
        json.dumps({"id": "job1", "binary": sys.executable, "args": ["--version"]})
    )
    handled = process_once(cfg)
    assert handled == 1
    assert not (cfg.inbox / "job1.json").exists()  # request consumed
    out = json.loads((cfg.outbox / "job1.json").read_text())
    assert out["id"] == "job1"
    assert out["returncode"] == 0


def test_malformed_request_does_not_raise(tmp_path):
    cfg = _cfg(tmp_path, {"git"})
    (cfg.inbox / "bad.json").write_text("{ not json")
    # Must not raise; the bad file is skipped and left in place.
    assert process_once(cfg) == 0


def test_load_config_unions_file_and_cli_allow(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"allowlist": ["git"], "data_dir": "d"}))
    cfg = load_config(cfg_file, data_dir=None, extra_allow=["pytest"])
    assert cfg.allowlist == {"git", "pytest"}
    assert cfg.data_dir == Path("d")


def test_load_config_defaults_to_empty_allowlist(tmp_path):
    cfg = load_config(tmp_path / "missing.json", data_dir=str(tmp_path), extra_allow=[])
    assert cfg.allowlist == set()  # fail-closed default
