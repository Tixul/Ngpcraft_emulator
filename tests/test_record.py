"""Video + sound recording (ngpc_record): the sound must stay on the picture.

The shell drains audio AFTER a tick's frames and throws audio away while rewind is
scrubbed; the recorder, not the caller, is what keeps the WAV exactly as long as the
frames recorded. These tests feed it the shell's habits and measure the result.
"""

from __future__ import annotations

import io
import json
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

import ngpc_record as rec

PER_FRAME = rec.SAMPLE_RATE / rec.FPS          # ~735.95 samples


def _fb():
    return [0x0F0] * (rec.WIDTH * rec.HEIGHT)


def _pcm(samples: int, value: int = 1000) -> bytes:
    return (value.to_bytes(2, "little", signed=True) * 2) * samples


def _wav_samples(path: Path) -> int:
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, 44100)
        return w.getnframes()


def _export_wav(r: rec.VideoRecording) -> Path:
    """The recording's own WAV, closed: the sound the MP4 or the AVI is made from."""
    r.close()
    return r._dir / "sound.wav"


def _avi_chunks(path: Path):
    """Walk an AVI: (headers by fourcc, movi chunks in order, idx1 entries)."""
    data = path.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"AVI "
    assert struct.unpack_from("<I", data, 4)[0] == len(data) - 8
    heads, movi, idx, movi_at = {}, [], [], None

    def walk(start, end):
        nonlocal movi_at
        pos = start
        while pos < end:
            fourcc, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
            body = data[pos + 8:pos + 8 + size]
            if fourcc == b"LIST":
                if body[:4] == b"movi":
                    movi_at = pos + 8
                    walk(pos + 12, pos + 8 + size)
                    assert pos + 8 + size <= end
                else:
                    walk(pos + 12, pos + 8 + size)
            elif fourcc == b"idx1":
                idx.extend(struct.iter_unpack("<4sIII", body))
            elif movi_at is not None and pos > movi_at:
                movi.append((fourcc, pos - movi_at, body))          # from "movi", as idx1
            else:
                heads.setdefault(fourcc, []).append(body)
            pos += 8 + size + (size & 1)
        assert pos == end

    walk(12, len(data))
    return heads, movi, idx


def test_audio_after_the_frames_lands_in_full(tmp_path: Path):
    """The shell's order: N frames, THEN their audio in one drain."""
    r = rec.VideoRecording(tmp_path / "a.mp4")
    for _tick in range(10):
        for _ in range(3):
            r.feed_frame(_fb)
        r.feed_audio(_pcm(round(3 * PER_FRAME)))
    assert _wav_samples(_export_wav(r)) == round(30 * PER_FRAME)


def test_audio_with_no_picture_does_not_pull_the_sound_ahead(tmp_path: Path):
    """Rewind scrubbing drains audio and records no frame: that sound must not end up
    in front of the picture."""
    r = rec.VideoRecording(tmp_path / "b.mp4")
    r.feed_frame(_fb)
    r.feed_audio(_pcm(round(PER_FRAME)))
    r.feed_audio(_pcm(rec.SAMPLE_RATE * 5, value=-7))       # 5 s of scrub audio
    for _ in range(59):
        r.feed_frame(_fb)
    wav = _export_wav(r)
    assert _wav_samples(wav) == round(60 * PER_FRAME)
    with wave.open(str(wav)) as w:
        head = w.readframes(round(PER_FRAME))
    assert head == _pcm(round(PER_FRAME))[:len(head)], "the first frame keeps ITS sound"


def test_missing_audio_is_padded_with_silence(tmp_path: Path):
    r = rec.VideoRecording(tmp_path / "c.mp4")
    for _ in range(120):
        r.feed_frame(_fb)
    assert _wav_samples(_export_wav(r)) == round(120 * PER_FRAME)


def test_nothing_recorded_leaves_no_file_and_no_scratch(tmp_path: Path):
    r = rec.VideoRecording(tmp_path / "d.mp4")
    assert r.export(None) == []
    assert list(tmp_path.iterdir()) == []


def test_length_limit_stops_the_recording(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(rec, "MAX_FRAMES", 5)
    r = rec.VideoRecording(tmp_path / "e.mp4")
    assert [r.feed_frame(_fb) for _ in range(6)] == [False] * 4 + [True, True]
    assert r.frames == 5
    r.discard()


@pytest.mark.skipif(rec.find_ffmpeg() is None or shutil.which("ffprobe") is None,
                    reason="ffmpeg/ffprobe not installed")
def test_mp4_has_the_picture_and_the_sound_at_the_same_length(tmp_path: Path):
    r = rec.VideoRecording(tmp_path / "f.mp4")
    for _ in range(180):                                     # ~3 s
        r.feed_frame(_fb)
        r.feed_audio(_pcm(round(PER_FRAME)))
    files = r.export(rec.find_ffmpeg())
    assert files == [tmp_path / "f.mp4"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.mp4"]   # no scratch left
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(files[0])],
        capture_output=True, text=True, check=True).stdout)["streams"]
    video = next(s for s in probe if s["codec_type"] == "video")
    audio = next(s for s in probe if s["codec_type"] == "audio")
    assert (video["width"], video["height"]) == (640, 608)
    assert int(video["nb_frames"]) == 180
    assert abs(float(video["duration"]) - 180 / rec.FPS) < 0.02
    assert abs(float(audio["duration"]) - 180 / rec.FPS) < 0.05


def test_without_ffmpeg_the_video_is_an_avi_with_picture_and_sound(tmp_path: Path):
    """Issue #35: the exe has no ffmpeg; the video must still be made, not the WAV alone."""
    from PIL import Image

    r = rec.VideoRecording(tmp_path / "g.mp4")
    for _ in range(90):
        r.feed_frame(_fb)
        r.feed_audio(_pcm(round(PER_FRAME)))
    files = r.export(None)
    assert files == [tmp_path / "g.avi"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["g.avi"]   # no scratch left
    heads, movi, idx = _avi_chunks(files[0])
    avih = struct.unpack("<10I4I", heads[b"avih"][0])
    assert (avih[4], avih[6], avih[8], avih[9]) == (90, 2, 320, 304)
    vstrh, astrh = heads[b"strh"]
    assert vstrh[:8] == b"vidsMJPG" and astrh[:4] == b"auds"
    scale, rate, _start, length = struct.unpack_from("<4I", vstrh, 20)
    assert (rate, scale, length) == (6144000, 515 * 199, 90)
    assert struct.unpack_from("<I", astrh, 32)[0] == round(90 * PER_FRAME)
    video = [b for f, _o, b in movi if f == b"00dc"]
    sound = b"".join(b for f, _o, b in movi if f == b"01wb")
    assert len(video) == 90 and len(sound) == round(90 * PER_FRAME) * 4
    assert sound == _pcm(round(90 * PER_FRAME))
    # The index points at every chunk, in order, with its true size.
    assert [(f, o, len(b)) for f, o, b in movi] == [(f, o, n) for f, _fl, o, n in idx]
    img = Image.open(io.BytesIO(video[0]))
    assert img.size == (320, 304)
    r_, g_, b_ = img.convert("RGB").getpixel((160, 152))
    assert g_ > 240 and r_ < 15 and b_ < 15                  # 0x0F0 = pure green


def test_avi_stops_cleanly_at_the_size_limit(tmp_path: Path, monkeypatch):
    r = rec.VideoRecording(tmp_path / "h.mp4")
    for _ in range(30):
        r.feed_frame(_fb)
        r.feed_audio(_pcm(round(PER_FRAME)))
    monkeypatch.setattr(rec, "AVI_LIMIT", 40_000)
    files = r.export(None)
    heads, movi, idx = _avi_chunks(files[0])
    kept = struct.unpack("<10I4I", heads[b"avih"][0])[4]
    assert 0 < kept < 30
    assert files[0].stat().st_size <= 40_000
    assert sum(1 for f, *_ in movi if f == b"00dc") == kept
    assert len(idx) == 2 * kept


def test_ffmpeg_dropped_beside_the_program_is_found(tmp_path: Path, monkeypatch):
    name = "ffmpeg.exe" if rec.os.name == "nt" else "ffmpeg"
    (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(rec.shutil, "which", lambda _n: None)
    monkeypatch.setattr(rec.sys, "frozen", True, raising=False)
    monkeypatch.setattr(rec.sys, "executable", str(tmp_path / "NgpCraftEmulator.exe"))
    assert rec.find_ffmpeg() == str(tmp_path / name)


@pytest.mark.skipif(shutil.which("ffprobe") is None or shutil.which("ffmpeg") is None,
                    reason="ffmpeg/ffprobe not installed")
def test_avi_reads_in_ffprobe_with_picture_and_sound_at_the_same_length(tmp_path: Path):
    r = rec.VideoRecording(tmp_path / "i.mp4")
    for _ in range(180):
        r.feed_frame(_fb)
        r.feed_audio(_pcm(round(PER_FRAME)))
    files = r.export(None)
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json",
         str(files[0])], capture_output=True, text=True, check=True).stdout)["streams"]
    video = next(s for s in probe if s["codec_type"] == "video")
    audio = next(s for s in probe if s["codec_type"] == "audio")
    assert video["codec_name"] == "mjpeg" and audio["codec_name"] == "pcm_s16le"
    assert (video["width"], video["height"]) == (320, 304)
    assert int(video["nb_read_frames"]) == 180
    assert abs(float(video["duration"]) - 180 / rec.FPS) < 0.02
    # PCM in AVI has no duration in ffprobe: decode it and count the samples.
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(files[0]), "-map", "0:a",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    assert len(pcm) // 4 == round(180 * PER_FRAME)
