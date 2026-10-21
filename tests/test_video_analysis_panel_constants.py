"""Tests for playback_params pacing helper and Space shortcut handling."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from volleyball_scout.ui.video_analysis_panel import (
    VideoAnalysisPanel,
    playback_params,
)


def test_playback_params_expected_tuples():
    assert playback_params(25.0, 0.25) == (160, 1)
    assert playback_params(25.0, 0.5) == (80, 1)
    assert playback_params(25.0, 1.0) == (40, 1)
    assert playback_params(25.0, 2.0) == (40, 2)
    assert playback_params(25.0, 3.0) == (40, 3)
    assert playback_params(25.0, 5.0) == (40, 5)


def test_playback_params_effective_fps_sanity():
    for speed in (0.25, 0.5, 1.0, 2.0, 3.0, 5.0):
        interval, step = playback_params(25.0, speed)
        effective_fps = 1000.0 * step / interval
        assert abs(effective_fps - 25.0 * speed) / (25.0 * speed) < 0.01


@pytest.fixture()
def panel(qtbot):
    p = VideoAnalysisPanel()
    qtbot.addWidget(p)
    p.show()
    p.total_frames = 100
    for w in (
        p.btn_back10,
        p.btn_back1,
        p.btn_play,
        p.btn_fwd1,
        p.btn_fwd10,
        p.timeline_slider,
        p.jump_spin,
        p.speed_combo,
    ):
        w.setEnabled(True)
    return p


def test_space_toggles_play_when_button_focused(panel):
    panel.btn_play.setFocus()
    QTest.keyClick(panel.btn_play, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    assert panel.playing is True
    QTest.keyClick(panel.btn_play, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    assert panel.playing is False


def test_space_toggles_play_when_slider_focused(panel):
    panel.timeline_slider.setFocus()
    QTest.keyClick(panel.timeline_slider, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    assert panel.playing is True


def test_space_types_in_editable_gesture_combo(panel):
    line_edit = panel.gesture_combo.lineEdit()
    panel.gesture_combo.setFocus()
    line_edit.setFocus()
    line_edit.setText("Serv")
    QTest.keyClick(line_edit, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    assert line_edit.text() == "Serv "
    assert panel.playing is False


def test_space_toggles_play_when_panel_focused(panel):
    panel.setFocus()
    QTest.keyClick(panel, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    assert panel.playing is True
