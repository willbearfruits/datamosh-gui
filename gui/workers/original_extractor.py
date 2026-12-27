"""Background worker: decode the un-moshed frames behind a moshed preview."""

from __future__ import annotations

import struct
from dataclasses import replace
from pathlib import Path

import mosh
from gui.models.clip_model import ClipProfile
from gui.workers.frame_extractor import FrameExtractor
from gui.workers.mosh_worker import build_clip_options


def original_frame_plan(clips: list[ClipProfile]) -> list[tuple[Path, list[int]]]:
    """For each segment, the source frame behind every frame the mosh would output.

    The engine itself decides which frames survive and repeat: it gets the real
    chunk list with each payload swapped for its frame number. The original view
    therefore has the moshed view's length, and the timeline playhead (which counts
    output frames) means the same moment in both.
    """
    options = build_clip_options(clips)
    parsed: dict[Path, list[mosh.AviChunk]] = {}
    markers: list[mosh.AviChunk] = []
    for clip_idx, clip in enumerate(clips):
        path = clip.normalized_path
        if path is None:
            raise RuntimeError("Clip has no normalized path")
        if path not in parsed:
            video = [c for c in mosh.parse_avi_file(path, clip_id=0).chunks if c.is_video]
            parsed[path] = [
                replace(c, data=struct.pack("<I", n)) for n, c in enumerate(video)
            ]
        total = len(parsed[path])
        if total <= 0:
            raise RuntimeError(f"No video frames found in {path}")
        start = max(0, clip.trim_start_frame)
        end = clip.trim_end_frame if clip.trim_end_frame > 0 else total
        end = max(start + 1, min(end, total))
        markers.extend(replace(c, clip_id=clip_idx) for c in parsed[path][start:end])

    plan: list[tuple[Path, list[int]]] = [(c.normalized_path, []) for c in clips]
    first = options[0]
    for chunk in mosh.process_chunks(
        markers,
        keep_initial_keyframes=first.keep_initial_keyframes,
        duplicate_count=first.duplicate_count,
        duplicate_gap=first.duplicate_gap,
        clip_options=options,
        drop_appended_first=False,
    ):
        plan[chunk.clip_id][1].append(struct.unpack("<I", chunk.data)[0])
    return plan


class OriginalExtractor(FrameExtractor):
    """Emit the clean source frames for a list of timeline segments."""

    def __init__(self, clips: list[ClipProfile], parent=None, *, target_width: int = 640) -> None:
        super().__init__(clips[0].normalized_path, parent, target_width=target_width)
        self._clips = clips

    def run(self) -> None:
        try:
            out = 0
            for path, wanted in original_frame_plan(self._clips):
                if self._abort:
                    break
                if not wanted:
                    continue
                pos = 0  # wanted is in source order; repeats are consecutive
                for src, img in enumerate(self._decode(path, wanted[-1] + 1)):
                    while pos < len(wanted) and wanted[pos] == src:
                        self.frame_ready.emit(out, img)
                        out += 1
                        pos += 1
            self.all_done.emit(out)
        except Exception as exc:
            self.error.emit(str(exc))
