"""Render long soundtracks in bounded intervals before the final MP4 mux."""

from dataclasses import dataclass
from pathlib import Path

from .tools import run


@dataclass(frozen=True)
class AudioSlice:
    file: Path
    seek: float
    start: float
    length: float


def mix_audio(ffmpeg, folder, events, duration, *, block_seconds=60):
    if not events:
        return None
    paths = []
    start = 0.0
    while start < duration:
        end = min(start + block_seconds, duration)
        parts = []
        for event in events:
            left = max(start, event.start)
            right = min(end, event.start + event.length)
            if left < right:
                parts.append(AudioSlice(event.file, event.seek + left - event.start, left - start, right - left))
        target = folder / f"sound-{len(paths):05}.wav"
        mix_block(ffmpeg, target, parts, end - start)
        paths.append(f"file '{target.name}'")
        start = end
    manifest = folder / "sound.ffconcat"
    manifest.write_text("\n".join(paths), encoding="utf-8")
    return manifest


def mix_block(ffmpeg, target, parts, duration):
    # Keep handles and Windows command-line length bounded even on dense dialogue tracks.
    initial = None
    groups = range(0, max(1, len(parts)), 24)
    for group in groups:
        output = target if group + 24 >= len(parts) else target.with_name(f"{target.stem}-{group}.wav")
        args = ["-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        filters = []
        if initial:
            args += ["-protocol_whitelist", "file", "-i", initial]
            filters.append("[1:a]anull[continued]")
        current = parts[group:group + 24]
        first_input = 2 if initial else 1
        inputs = ["[0:a]", "[continued]"] if initial else ["[0:a]"]
        for i, part in enumerate(current, first_input):
            args += ["-ss", f"{part.seek:.6f}", "-protocol_whitelist", "file", "-i", part.file]
            filters.append(f"[{i}:a:0]atrim=duration={part.length:.6f},asetpts=PTS-STARTPTS,"
                           "aresample=48000,aformat=channel_layouts=stereo,"
                           f"adelay={round(part.start * 1000)}:all=1[a{i}]")
            inputs.append(f"[a{i}]")
        if current:
            filters.append("".join(inputs) + f"amix=inputs={len(inputs)}:duration=first:normalize=0[out]")
            args += ["-filter_complex", ";".join(filters), "-map", "[out]"]
        run(ffmpeg, [*args, "-t", f"{duration:.6f}", "-ar", 48000, "-ac", 2, "-c:a", "pcm_f32le", output],
            timeout=max(180, round(duration * 4)))
        if initial:
            initial.unlink()
        initial = output
