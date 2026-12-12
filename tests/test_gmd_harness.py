"""Tests for GmdHarness (Gemini Web CLI delegation)."""

from __future__ import annotations

import shutil

from workagent import backend, doctor, store
from workagent.acp_harness import OmpAcpHarness
from workagent.agy_harness import AgyAcpHarness
from workagent.gmd_harness import GmdHarness


def test_gmd_registered_and_capabilities():
    assert "gmd" in backend.HARNESSES
    assert "gmd" in store.SUPPORTED_HARNESSES
    assert isinstance(backend.get_harness("gmd"), GmdHarness)

    assert AgyAcpHarness.supports_acp is True
    assert AgyAcpHarness.supports_model_options is True
    assert AgyAcpHarness.supports_bare_terminal is True

    assert OmpAcpHarness.supports_acp is True
    assert OmpAcpHarness.supports_model_options is True
    assert OmpAcpHarness.supports_bare_terminal is True

    h = GmdHarness()
    assert h.name == "gmd"
    assert h.label == "Gemini Web"
    assert h.supports_acp is False
    assert h.supports_model_options is True
    assert h.supports_bare_terminal is False
    assert h.watches_headless is False
    assert h.need_judgment() is False
    assert h.judge_argv == ["--no-prefix"]


def test_doctor_checks_gmd_or_gemdelegate(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    assert doctor.check()["tools"]["gmd"] is True

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gemdelegate" if name == "gemdelegate" else None)
    assert doctor.check()["tools"]["gmd"] is True

    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert doctor.check()["tools"]["gmd"] is False
