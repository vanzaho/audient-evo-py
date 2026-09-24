"""evoqt GUI tests - offscreen Qt with the demo controller, no hardware."""

import os

import pytest

pytest.importorskip("PyQt6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from evo import config as cfg  # noqa: E402
from evo.devices import EVO4, EVO8  # noqa: E402
from evoqt import EvoWindow  # noqa: E402
from evotui import DemoController  # noqa: E402


@pytest.fixture
def win(request, tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "CONFIG_DIR", tmp_path)
    QApplication.instance() or QApplication([])
    evo = DemoController(request.param)
    w = EvoWindow(evo)
    yield w
    w.timer.stop()


@pytest.mark.parametrize("win", [EVO4, EVO8], indirect=True)
def test_controls_match_spec(win):
    keys = {row.key for row in win.controls}
    assert {f"input{i + 1}" for i in range(win.spec.num_inputs)} <= keys
    assert ("monitor" in keys) == win.spec.has_monitor


@pytest.mark.parametrize("win", [EVO4], indirect=True)
def test_slider_sets_gain(win):
    row = next(r for r in win.controls if r.key == "input1")
    row.slider.setValue(33)
    assert win.evo.decode_status(b"")["input1"]["gain"] == 33
    assert row.value.text() == "+33.0 dB"


@pytest.mark.parametrize("win", [EVO4], indirect=True)
def test_mixer_slider_saves_state(win):
    sec = win.mixer_sections[0]
    sec.rows["volume"][0].setValue(-6)
    state = cfg.load_mixer_state(win.spec.name)
    assert state is not None
    assert cfg.flat_mixer_output_state(state, win.spec)[sec.key]["volume"] == -6
