"""Background worker: decode video frames for preview display."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Iterator, Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

# Try OpenCV first, fall back to ffmpeg pipe
try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


class FrameExtractor(QThread):
    """Decode frames from a video file, emitting QImages."""

    frame_ready = Signal(int, QImage)  # frame_index, image
    all_done = Signal(int)             # total frame count
    error = Signal(str)

    def __init__(
        self,
        video_path: Path,
        parent=None,
        *,
        max_frames: Optional[int] = None,
        target_width: int = 640,
    ) -> None:
        super().__init__(parent)
        self._path = video_path
        self._max_frames = None if max_frames is None else max(1, int(max_frames))
        self._target_width = target_width
        self._abort = False

    def abort(self) -> None:
        self._abort = True

    def run(self) -> None:
        try:
            idx = 0
            for img in self._decode(self._path, self._max_frames):
                self.frame_ready.emit(idx, img)
                idx += 1
            self.all_done.emit(idx)
        except Exception as exc:
            self.error.emit(str(exc))

    def _decode(self, path: Path, max_frames: Optional[int] = None) -> Iterator[QImage]:
        """Yield decoded frames in order until the end, max_frames or abort()."""
        if HAS_CV2:
            return self._decode_cv2(path, max_frames)
        return self._decode_ffmpeg(path, max_frames)

    def _decode_cv2(self, path: Path, max_frames: Optional[int]) -> Iterator[QImage]:
        cap = cv2.VideoCapture(str(path))
        try:
            if not cap.isOpened():
                raise RuntimeError("Could not open video with OpenCV")

            idx = 0
            while not self._abort and (max_frames is None or idx < max_frames):
                ret, frame = cap.read()
                if not ret:
                    break

                h, w = frame.shape[:2]
                if w > self._target_width:
                    scale = self._target_width / w
                    new_w = self._target_width
                    new_h = int(h * scale)
                    frame = cv2.resize(frame, (new_w, new_h))

                h, w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                yield QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
                idx += 1
        finally:
            cap.release()

    def _decode_ffmpeg(self, path: Path, max_frames: Optional[int]) -> Iterator[QImage]:
        # Probe dimensions first
        probe = subprocess.run(
            [
                "ffprobe", "-v", "quiet",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "csv=p=0",
                str(path),
            ],
            capture_output=True, text=True, timeout=5,
        )
        if probe.returncode != 0:
            raise RuntimeError("ffprobe failed")

        parts = probe.stdout.strip().split(",")
        orig_w, orig_h = int(parts[0]), int(parts[1])
        if orig_w > self._target_width:
            scale = self._target_width / orig_w
            out_w = self._target_width
            out_h = int(orig_h * scale)
            # Make even
            out_h = out_h + (out_h % 2)
        else:
            out_w, out_h = orig_w, orig_h

        cmd = [
            "ffmpeg", "-i", str(path),
            "-vf", f"scale={out_w}:{out_h}",
        ]
        if max_frames is not None:
            cmd.extend(["-frames:v", str(max_frames)])
        cmd.extend([
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-v", "quiet",
            "-",
        ])

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        frame_size = out_w * out_h * 3
        idx = 0
        finished = False
        try:
            while not self._abort and (max_frames is None or idx < max_frames):
                data = proc.stdout.read(frame_size)
                if len(data) < frame_size:
                    finished = True
                    break
                yield QImage(data, out_w, out_h, out_w * 3, QImage.Format.Format_RGB888).copy()
                idx += 1
        finally:
            # Also runs when the caller stops early, so ffmpeg never lingers.
            proc.stdout.close()
            if not finished:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
