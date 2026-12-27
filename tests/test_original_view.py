"""Imports start on the original picture; glitch edits switch to the moshed one (#8)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

import mosh
from gui.main_window import MainWindow
from gui.models.clip_model import ClipProfile
from gui.models.project import Project
from gui.widgets.preview_widget import PreviewWidget
from gui.workers import original_extractor
from gui.workers.normalize_worker import NormalizeWorker
from gui.workers.original_extractor import OriginalExtractor, original_frame_plan


def _has_ffmpeg() -> bool:
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return "libxvid" in out.stdout


needs_ffmpeg = pytest.mark.skipif(not _has_ffmpeg(), reason="needs ffmpeg with libxvid")


def _chunks(keys: str) -> list[mosh.AviChunk]:
    """'K' = keyframe, 'P' = P-frame, 'a' = audio."""
    return [
        mosh.AviChunk(b"01wb" if k == "a" else b"00dc", 0, b"x", k != "a", k == "K",
                      1 if k == "a" else 0, 0)
        for k in keys
    ]


@pytest.fixture
def fake_avi(monkeypatch):
    files: dict[Path, str] = {}
    monkeypatch.setattr(
        original_extractor.mosh, "parse_avi_file",
        lambda path, clip_id: mosh.AviStructure(bytearray(), b"", b"", _chunks(files[path])),
    )
    return files


def _clip(path: Path, **kw) -> ClipProfile:
    return ClipProfile(source_path=path, normalized_path=path, **kw)


def test_plan_follows_dropped_keyframes_and_duplicates(fake_avi):
    a = Path("a.avi")
    fake_avi[a] = "KaPPKaPP"  # video frames 0..5, keyframes 0 and 3
    assert original_frame_plan([_clip(a)]) == [(a, [0, 1, 2, 4, 5])]
    assert original_frame_plan([_clip(a, duplicate_count=1, duplicate_gap=2)]) == [
        (a, [0, 1, 2, 2, 4, 5, 5])
    ]


def test_plan_handles_trims_of_the_same_file(fake_avi):
    a = Path("a.avi")
    fake_avi[a] = "KPPKPP"
    plan = original_frame_plan([
        _clip(a, trim_start_frame=0, trim_end_frame=2),
        _clip(a, trim_start_frame=2, trim_end_frame=6, drop_first_keyframe=True),
    ])
    assert plan == [(a, [0, 1]), (a, [2, 4, 5])]


def test_preview_starts_on_original_and_reset_returns_to_it(qtbot):
    widget = PreviewWidget(Project())
    qtbot.addWidget(widget)
    assert widget._show_original and widget._btn_original.isChecked()
    widget.show_moshed()
    assert not widget._show_original and widget._btn_moshed.isChecked()
    widget.reset()
    assert widget._show_original and widget._btn_original.isChecked()
    widget.shutdown()


@pytest.fixture
def window(qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    win.project.add_clip(ClipProfile(source_path=Path("clip.mp4")))
    win.project.select_clip(0)
    yield win
    win.preview_widget.shutdown()
    win._set_clean()  # no "unsaved changes" dialog on close


def test_editing_a_setting_shows_the_mosh(window):
    window.settings_panel._push_settings()  # nothing changed
    assert window.preview_widget._show_original
    window.settings_panel._dup_count.set_value(3)
    window.settings_panel._push_settings()
    assert not window.preview_widget._show_original


def test_drop_first_shows_the_mosh(window):
    window.settings_panel._drop_first_kf.setChecked(True)
    assert not window.preview_widget._show_original


# -- Import size ----------------------------------------------------------------

@pytest.mark.parametrize("asked,expected", [
    ({}, {"width": None, "height": None, "long_side": 1280}),
    ({"width": 1280}, {"width": None, "height": None, "long_side": 1280}),  # dialog default
    ({"width": 640}, {"width": 640, "height": None, "long_side": 1280}),
    ({"height": 720}, {"width": 1280, "height": 720, "long_side": 1280}),
])
def test_worker_uses_preset_as_long_side_unless_a_size_is_set(monkeypatch, asked, expected):
    seen = {}
    monkeypatch.setattr(mosh, "normalize_to_xvid", lambda src, dst, **kw: seen.update(kw))
    NormalizeWorker(Path("in.mp4"), 0, **asked).run()
    assert {k: seen[k] for k in expected} == expected


def _make(path: Path, size: str, extra: str = "") -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=0.5",
         "-f", "lavfi", "-i", f"mandelbrot=s={size}:r=30",
         "-filter_complex",
         f"[1:v]trim=duration=0.5[b];[0:v][b]concat=n=2:v=1{extra}[v]", "-map", "[v]",
         "-c:v", "ffv1", str(path)],
        check=True,
    )
    return path


@needs_ffmpeg
@pytest.mark.parametrize("size,extra,options,expected", [
    ("1080x1920", "", {"long_side": 1280}, "720,1280"),
    ("1920x1080", "", {"long_side": 1280}, "1280,720"),
    ("854x480", "", {"long_side": 1280}, "1280,720"),   # small clips still match big ones
    ("720x576", ",setsar=16/15", {"long_side": 1280}, "1280,960"),  # anamorphic 4:3
    ("1080x1920", "", {"width": 1280}, "1280,2276"),    # an explicit width is obeyed
])
def test_import_size_and_square_pixels(tmp_path, size, extra, options, expected):
    out = tmp_path / "out.avi"
    mosh.normalize_to_xvid(_make(tmp_path / "in.mkv", size, extra), out, **options)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,sample_aspect_ratio", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert re.fullmatch(rf"{expected},(1:1|N/A|0:1)", probe), probe


@needs_ffmpeg
def test_original_view_shows_the_second_scene_clean(tmp_path):
    """The default mosh smears across the cut; the original view must not."""
    src = _make(tmp_path / "in.mkv", "320x240")
    avi = tmp_path / "clip.avi"
    mosh.normalize_to_xvid(src, avi, gop=10)
    clip = _clip(avi)
    plan = original_frame_plan([clip])[0][1]
    clean: list = []
    worker = OriginalExtractor([clip])
    worker.frame_ready.connect(lambda _i, img: clean.append(img))
    errors: list = []
    worker.error.connect(errors.append)
    worker.run()
    assert errors == []
    assert len(clean) == len(plan) < 30  # same length as the mosh, keyframes gone

    # Every emitted frame is exactly the converted clip's frame of that number.
    direct = list(OriginalExtractor([clip])._decode(avi))
    assert all(clean[i] == direct[n] for i, n in enumerate(plan))
    # And it differs from the moshed picture after the cut.
    moshed = tmp_path / "moshed.avi"
    mosh.rewrite_avi(avi, moshed, 1, 0, 1)
    assert list(worker._decode(moshed))[20] != clean[20]
