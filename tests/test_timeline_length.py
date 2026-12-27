"""The timeline must show a whole clip whichever import worker finishes first."""

from pathlib import Path

import pytest

from gui.models.clip_model import ClipProfile
from gui.models.project import Project
from gui.widgets.timeline_widget import TimelineWidget
from gui.workers.keyframe_analyzer import FrameInfo


@pytest.mark.parametrize("total_frames", [0, 270])  # 0 = frame count not probed yet
def test_untrimmed_clip_uses_analyzed_length(qtbot, monkeypatch, total_frames):
    monkeypatch.setattr(TimelineWidget, "_analyze_clip", lambda *a: None)
    project = Project()
    widget = TimelineWidget(project)
    qtbot.addWidget(widget)
    path = Path("clip.avi")
    clip = ClipProfile(source_path=path, normalized_path=path, total_frames=total_frames)
    project.add_clip(clip)
    widget._on_frames_ready(id(clip), [FrameInfo(i, i == 0, i / 30) for i in range(270)])
    assert widget._canvas._regions[0].source_frame_count == 270


def test_trimmed_clip_keeps_its_trim(qtbot, monkeypatch):
    monkeypatch.setattr(TimelineWidget, "_analyze_clip", lambda *a: None)
    project = Project()
    widget = TimelineWidget(project)
    qtbot.addWidget(widget)
    path = Path("clip.avi")
    clip = ClipProfile(source_path=path, normalized_path=path, total_frames=270)
    project.add_clip(clip)
    project.timeline_items[0].out_frame = 100
    widget._on_frames_ready(id(clip), [FrameInfo(i, i == 0, i / 30) for i in range(270)])
    assert widget._canvas._regions[0].source_frame_count == 100
