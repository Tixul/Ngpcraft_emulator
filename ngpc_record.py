"""Video + sound recording to MP4, in emulated frames; encoding never touches the core.

The GIF button answers "show this in a gallery": a few seconds, no sound, held in
memory. This one answers "show the game": minutes, with its music, streamed to disk as
it plays -- raw frames and a WAV beside them -- and muxed by ffmpeg at the end.

⚡ SYNC IS OWNED HERE, NOT BY THE CALLER. The shell drains the core's audio once per
tick, AFTER the tick's frames ran, and also drains it (and throws it away) while the
player scrubs rewind. Writing audio as it arrives would let those two habits pull the
sound away from the picture. So the WAV is only ever allowed to be as long as the
frames already recorded -- at the CONSOLE's rate, 6.144 MHz / (515 x 199) -- extra sound
waits in a short buffer, and whatever is missing at the end is padded with silence.
Fast-forward and slow motion therefore record at real speed, sound included.

Without ffmpeg (the Windows exe does not ship it, and few players have it on the PATH:
issue #35) the video is still made, here, in Python: an AVI holding Motion-JPEG frames
and the PCM sound. Every common player and video site reads it; it is just bigger than
the MP4.
"""
from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

FPS = 6144000.0 / (515.0 * 199.0)       # 59.9227 -- the console's, not 60
SAMPLE_RATE = 44100
BYTES_PER_SAMPLE = 4                     # stereo, signed 16-bit
WIDTH, HEIGHT = 160, 152
SCALE = 4                                # 640 x 608: nearest-neighbour, no blur
MAX_FRAMES = int(FPS * 60 * 10)          # ten minutes, ~2.6 GB of raw frames at most
_SLACK = SAMPLE_RATE // 2                # audio allowed to run ahead, in samples


def find_ffmpeg() -> str | None:
    """On the PATH, or dropped beside the emulator (the exe's folder, or the sources')."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    here = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    for folder in (here, here / "ffmpeg", here / "ffmpeg" / "bin"):
        if (folder / name).is_file():
            return str(folder / name)
    return None


# AVI 1.0 offsets are 32-bit and some players read them signed: stay under 2 GB.
AVI_LIMIT = 0x7F000000
JPEG_QUALITY = 90
# x2, not the MP4's x4: a detailed screen is ~100 KB a frame in JPEG at x4, which fills
# 2 GB in five minutes; at x2 ten minutes fit. 4:2:0 chroma still lines up with the
# 2x2 blocks, so no colour bleeds across a pixel edge.
AVI_SCALE = 2


def _chunk(fourcc: bytes, data: bytes) -> bytes:
    return fourcc + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")


def write_avi(frames_path: Path, wav_path: Path, out: Path, frames: int) -> int:
    """Motion-JPEG + PCM AVI, made without ffmpeg. Frame i carries the sound samples
    round(i*SR/FPS) .. round((i+1)*SR/FPS), so the picture and the sound share one
    clock, as in the WAV. Returns the frames written (fewer only past AVI_LIMIT)."""
    from PIL import Image

    w, h = WIDTH * AVI_SCALE, HEIGHT * AVI_SCALE
    frame_bytes = WIDTH * HEIGHT * 3
    rate, scale = 6144000, 515 * 199                       # FPS as an exact ratio
    with wave.open(str(wav_path)) as wav, open(frames_path, "rb") as raw, \
            open(out, "wb") as f:
        def headers(n_frames: int, n_samples: int, biggest: int) -> bytes:
            avih = struct.pack("<10I4I", round(1e6 / FPS), 4 * 1024 * 1024, 0,
                               0x10 | 0x100, n_frames, 0, 2, biggest, w, h, 0, 0, 0, 0)
            vstrh = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"vids", b"MJPG", 0, 0, 0, 0,
                                scale, rate, 0, n_frames, biggest, 0xFFFFFFFF, 0,
                                0, 0, w, h)
            vstrf = struct.pack("<IiiHH4sIiiII", 40, w, h, 1, 24, b"MJPG", w * h * 3,
                                0, 0, 0, 0)
            astrh = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"auds", b"\0\0\0\0", 0, 0, 0,
                                0, BYTES_PER_SAMPLE, SAMPLE_RATE * BYTES_PER_SAMPLE, 0,
                                n_samples, SAMPLE_RATE, 0xFFFFFFFF, BYTES_PER_SAMPLE,
                                0, 0, 0, 0)
            astrf = struct.pack("<HHIIHH", 1, 2, SAMPLE_RATE,
                                SAMPLE_RATE * BYTES_PER_SAMPLE, BYTES_PER_SAMPLE, 16)
            hdrl = (b"hdrl" + _chunk(b"avih", avih)
                    + _chunk(b"LIST", b"strl" + _chunk(b"strh", vstrh) + _chunk(b"strf", vstrf))
                    + _chunk(b"LIST", b"strl" + _chunk(b"strh", astrh) + _chunk(b"strf", astrf)))
            return _chunk(b"LIST", hdrl)

        head = headers(0, 0, 0)                            # placeholder, same length
        f.write(b"RIFF\0\0\0\0AVI " + head + b"LIST\0\0\0\0movi")
        movi = f.tell() - 4                                # idx1 offsets count from here
        index = []
        biggest = written = samples = 0
        for i in range(frames):
            rgb = raw.read(frame_bytes)
            if len(rgb) < frame_bytes:
                break
            img = Image.frombuffer("RGB", (WIDTH, HEIGHT), rgb, "raw", "RGB", 0, 1)
            buf = io.BytesIO()
            img.resize((w, h), Image.NEAREST).save(buf, "JPEG", quality=JPEG_QUALITY,
                                                   subsampling=2)
            jpeg = buf.getvalue()
            end = round((i + 1) * SAMPLE_RATE / FPS)
            pcm = wav.readframes(end - samples)
            if f.tell() + len(jpeg) + len(pcm) + 16 * (len(index) + 2) + 64 > AVI_LIMIT:
                break
            for fourcc, data, flags in ((b"00dc", jpeg, 0x10), (b"01wb", pcm, 0x10)):
                index.append(struct.pack("<4sIII", fourcc, flags, f.tell() - movi, len(data)))
                f.write(_chunk(fourcc, data))
            biggest = max(biggest, len(jpeg), len(pcm))
            samples += len(pcm) // BYTES_PER_SAMPLE
            written += 1
        movi_end = f.tell()
        f.write(_chunk(b"idx1", b"".join(index)))
        total = f.tell()
        f.seek(4)
        f.write(struct.pack("<I", total - 8))
        f.seek(12)
        f.write(headers(written, samples, biggest))
        f.seek(movi - 4)                                   # LIST size counts "movi"
        f.write(struct.pack("<I", movi_end - movi))
    return written


class VideoRecording:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._dir = Path(tempfile.mkdtemp(prefix=".rec_", dir=self.path.parent))
        self._raw = open(self._dir / "frames.rgb", "wb")
        self._wav = wave.open(str(self._dir / "sound.wav"), "wb")
        self._wav.setnchannels(2)
        self._wav.setsampwidth(2)
        self._wav.setframerate(SAMPLE_RATE)
        self.frames = 0
        self._written = 0                # audio samples in the WAV
        self._pending = bytearray()
        self.closed = False

    def _target(self) -> int:
        return round(self.frames * SAMPLE_RATE / FPS)

    def feed_frame(self, framebuffer) -> bool:
        """One emulated frame. Returns True once the length limit is reached."""
        if self.closed or self.frames >= MAX_FRAMES:
            return True
        a = np.asarray(framebuffer(), dtype=np.uint16).reshape(HEIGHT, WIDTH)
        rgb = np.stack(((a & 15) * 17, ((a >> 4) & 15) * 17, ((a >> 8) & 15) * 17),
                       axis=-1).astype(np.uint8)
        self._raw.write(rgb.tobytes())
        self.frames += 1
        self._flush_audio()
        return self.frames >= MAX_FRAMES

    def feed_audio(self, pcm: bytes) -> None:
        if self.closed or not pcm:
            return
        self._pending += pcm
        self._flush_audio()

    def _flush_audio(self) -> None:
        room = self._target() - self._written
        if room > 0 and self._pending:
            take = min(room, len(self._pending) // BYTES_PER_SAMPLE) * BYTES_PER_SAMPLE
            self._wav.writeframes(bytes(self._pending[:take]))
            del self._pending[:take]
            self._written += take // BYTES_PER_SAMPLE
        # Sound with no picture to go with it (rewind scrubbing): keep only a little.
        excess = len(self._pending) - _SLACK * BYTES_PER_SAMPLE
        if excess > 0:
            del self._pending[:excess - excess % BYTES_PER_SAMPLE]

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._flush_audio()
        missing = self._target() - self._written
        if missing > 0:
            self._wav.writeframes(bytes(missing * BYTES_PER_SAMPLE))
            self._written += missing
        self._wav.close()
        self._raw.close()

    def export(self, ffmpeg: str | None) -> list[Path]:
        """Close, then write the MP4 (or, with no ffmpeg, an MJPEG AVI). Returns the
        files produced; the scratch folder is removed either way."""
        self.close()
        try:
            if self.frames == 0:
                return []
            if ffmpeg is None:
                avi = self.path.with_suffix(".avi")
                tmp = self.path.with_name(self.path.stem + ".part.avi")
                try:
                    write_avi(self._dir / "frames.rgb", self._dir / "sound.wav", tmp,
                              self.frames)
                except BaseException:
                    if tmp.exists():
                        tmp.unlink()
                    raise
                os.replace(tmp, avi)
                return [avi]
            tmp = self.path.with_name(self.path.stem + ".part.mp4")
            cmd = [ffmpeg, "-y", "-loglevel", "error",
                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}",
                   "-r", f"{FPS:.6f}", "-i", str(self._dir / "frames.rgb"),
                   "-i", str(self._dir / "sound.wav"),
                   "-vf", f"scale={WIDTH * SCALE}:{HEIGHT * SCALE}:flags=neighbor",
                   # 4x4 blocks and 4:2:0 chroma line up exactly: no colour bleed.
                   "-c:v", "libx264", "-preset", "medium", "-crf", "16",
                   "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                   "-movflags", "+faststart", str(tmp)]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            done = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
            if done.returncode != 0:
                if tmp.exists():
                    tmp.unlink()
                raise RuntimeError(done.stderr.strip().splitlines()[-1]
                                   if done.stderr.strip() else f"ffmpeg exit {done.returncode}")
            os.replace(tmp, self.path)
            return [self.path]
        finally:
            shutil.rmtree(self._dir, ignore_errors=True)

    def discard(self) -> None:
        self.close()
        shutil.rmtree(self._dir, ignore_errors=True)


def install_button(page, layout, repo):
    """The REC button: click to start, click to stop. Lazy Qt imports, like ngpc_gif."""
    from PyQt6.QtCore import QThread, Qt, pyqtSignal
    from PyQt6.QtWidgets import QPushButton
    import ngpc_settings as cfg

    def t(key):
        return cfg.tr(cfg.language(page._settings), key)

    class Encoder(QThread):
        result = pyqtSignal(str)

        def __init__(self, recording):
            super().__init__(page)
            self.recording = recording

        def run(self):
            try:
                ffmpeg = find_ffmpeg()
                files = self.recording.export(ffmpeg)
                if not files:
                    self.result.emit(t("rec_empty"))
                elif ffmpeg is None:
                    self.result.emit(t("rec_no_ffmpeg").format(name=files[0].name))
                else:
                    self.result.emit(t("rec_saved").format(name=files[0].name))
            except Exception as exc:
                self.result.emit(t("rec_failed") + str(exc))

    button = QPushButton("⏺")
    button.setObjectName("barBtn")
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setToolTip(t("rec_tooltip"))
    layout.addWidget(button)
    page._rec_btn = button
    page._rec = None
    page._rec_encoder = None

    def finish(wait=False):
        rec, page._rec = page._rec, None
        button.setText("⏺")
        if rec is not None:
            worker = Encoder(rec)
            page._rec_encoder = worker
            button.setEnabled(False)
            worker.result.connect(lambda msg: page._flash(msg, 4000))
            worker.finished.connect(lambda: button.setEnabled(True))
            worker.start()
        if wait and page._rec_encoder is not None:
            page._rec_encoder.wait()

    def feed_frame():
        rec = page._rec
        if rec is None or page.machine is None:
            return
        try:
            full = rec.feed_frame(page.machine.framebuffer)
            if rec.frames % 30 == 0:
                button.setText(f"■ {int(rec.frames / FPS)} s")
            if full:
                finish()
        except Exception as exc:
            page._rec = None
            rec.discard()
            button.setText("⏺")
            page._flash(t("rec_failed") + str(exc), 4000)

    def feed_audio(pcm):
        if page._rec is not None:
            page._rec.feed_audio(pcm)

    def toggle():
        if page._rec is not None:
            finish()
            return
        if page.machine is None:
            return
        from datetime import datetime
        folder = Path(cfg.screenshot_dir(page._settings) or repo / "screenshots")
        stem = page._rom_path.stem if page._rom_path else "ngpc"
        page._rec = VideoRecording(folder / f"{stem}_{datetime.now():%Y%m%d_%H%M%S}.mp4")
        button.setText("■ 0 s")
        page.setFocus()

    button.clicked.connect(toggle)
    page._rec_finish = finish
    page._rec_feed = feed_frame
    page._rec_audio = feed_audio
