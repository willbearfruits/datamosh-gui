"""Background worker for ffmpeg normalization to Xvid AVI."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QThread, Signal

import mosh


class NormalizeWorker(QThread):
    """Normalizes a video file to Xvid AVI in a temp directory."""

    progress = Signal(int, int)       # row, percent (0-100)
    finished_ok = Signal(int, str)    # row, output_path
    error = Signal(int, str)          # row, error_message

    def __init__(
        self,
        source: Path,
        row: int,
        parent=None,
        *,
        preset: str = "balanced",
        width: int | None = None,
        height: int | None = None,
        qscale: int | None = None,
        gop: int | None = None,
        keep_audio: bool = True,
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._row = row
        self._preset = preset
        self._width = width
        self._height = height
        self._qscale = qscale
        self._gop = gop
        self._keep_audio = keep_audio

    def run(self) -> None:
        tmp_dir: Path | None = None
        try:
            self.progress.emit(self._row, 0)

            preset_cfg = mosh.NORMALIZE_PRESETS.get(self._preset, mosh.NORMALIZE_PRESETS["balanced"])
            height = self._height
            width = self._width
            # The import dialog fills in the preset's own number, so that value means
            # "use the preset" (its long side), not a width the user typed.
            if not height and width == preset_cfg["width"]:
                width = None
            elif height and not width:
                width = preset_cfg["width"]
            qscale = self._qscale if self._qscale else preset_cfg["qscale"]
            gop = self._gop if self._gop else preset_cfg["gop"]
            keep_audio = self._keep_audio

            tmp_dir = Path(tempfile.mkdtemp(prefix="datamosh-norm-"))
            out_path = tmp_dir / f"{self._source.stem}_normalized.avi"

            self.progress.emit(self._row, 10)

            mosh.normalize_to_xvid(
                self._source,
                out_path,
                width=width,
                height=height,
                qscale=qscale,
                gop=gop,
                keep_audio=keep_audio,
                long_side=preset_cfg["width"],
            )

            self.progress.emit(self._row, 100)
            self.finished_ok.emit(self._row, str(out_path))

        except Exception as exc:
            # Don't leak the temp dir in %TEMP%/tmp when normalization fails.
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            self.error.emit(self._row, str(exc))
