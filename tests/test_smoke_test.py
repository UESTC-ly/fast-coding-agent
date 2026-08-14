"""Offline contract tests for the configurable live-provider smoke gate."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from qqcode.models.protocol import CostLedger

_SMOKE = Path(__file__).resolve().parent.parent / "scripts" / "smoke_test.py"


def _load_smoke_module() -> Any:
    spec = importlib.util.spec_from_file_location("qqcode_smoke_test", _SMOKE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["qqcode_smoke_test"] = module
    spec.loader.exec_module(module)
    return module


smoke = _load_smoke_module()


def test_cli_requires_explicit_provider_and_model() -> None:
    with pytest.raises(SystemExit):
        smoke.parse_args([])
    with pytest.raises(SystemExit):
        smoke.parse_args(["--provider", "openai"])
    with pytest.raises(SystemExit):
        smoke.parse_args(["--provider", "openai", "--model", "model-x"])

    args = smoke.parse_args(
        ["--provider", "openai", "--model", "model-x", "--effort", "high"]
    )

    assert args.provider == "openai"
    assert args.model == "model-x"
    assert args.effort == "high"


def test_run_provider_pins_model_and_forwards_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    ledger = CostLedger()

    def fake_build_client(config: Any, **kwargs: Any) -> tuple[object, CostLedger]:
        captured["config"] = config
        captured.update(kwargs)
        return object(), ledger

    monkeypatch.setattr(smoke, "build_client", fake_build_client)
    monkeypatch.setattr(smoke, "CHECKS", ())

    results, got_ledger = smoke.run_provider(
        object(), "openai", "model-x", reasoning_effort="high"
    )

    assert results == []
    assert got_ledger is ledger
    assert set(captured["tier_models"].values()) == {"model-x"}
    assert captured["reasoning_effort"] == "high"


def test_main_fails_gate_when_structured_output_error_was_recovered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = CostLedger()
    ledger.structured_output_errors = 1
    monkeypatch.setattr(smoke.Config, "from_env", lambda: object())
    monkeypatch.setattr(
        smoke,
        "run_provider",
        lambda *_args, **_kwargs: (
            [smoke.CheckResult(name="probe", ok=True, detail="ok")],
            ledger,
        ),
    )

    code = smoke.main(
        ["--provider", "openai", "--model", "model-x", "--effort", "low"]
    )

    assert code == 1


def test_main_writes_auditable_smoke_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = CostLedger()
    fake_fingerprint = {"commit": "abc123", "dirty": False}
    monkeypatch.setattr(smoke.Config, "from_env", lambda: object())
    monkeypatch.setattr(
        smoke,
        "run_provider",
        lambda *_args, **_kwargs: (
            [smoke.CheckResult(name="probe", ok=True, detail="ok")],
            ledger,
        ),
    )
    monkeypatch.setattr(
        smoke,
        "capture_git_fingerprint",
        lambda _path: fake_fingerprint,
    )
    output = tmp_path / "smoke.json"

    code = smoke.main(
        [
            "--provider",
            "openai",
            "--model",
            "model-x",
            "--effort",
            "low",
            "--output",
            str(output),
        ]
    )

    receipt = json.loads(output.read_text())
    assert code == 0
    assert receipt["status"] == "passed"
    assert receipt["provider"] == "openai"
    assert receipt["model"] == "model-x"
    assert receipt["checks"] == [{"name": "probe", "ok": True, "detail": "ok"}]
    assert receipt["source_pre"] == receipt["source_post"]
    assert receipt["source_pre"] == fake_fingerprint
