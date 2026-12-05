"""Local media checks and intermediate MP4 export for the film project."""

import base64
import shutil
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from .chat import chat_config
from .platforms import APIError
from .studio import IMAGE_MODEL, linked_cards, shot_prompt
from .studio_store import uid, video_track
from .tools import probe, program, run

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm"}
AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
SIZES = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (960, 960)}


def project_folder(db, identifier):
    root = db.path.parent.resolve()
    folder = (root / "studio" / str(identifier)).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("Каталог студии должен находиться внутри папки проекта.")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def media_path(folder, name):
    candidate = (folder / name).resolve()
    if not name or not candidate.is_relative_to(folder) or not candidate.is_file():
        raise ValueError("Файл проекта недоступен.")
    return candidate


def import_media(folder, source, extensions):
    source = Path(source).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in extensions:
        raise ValueError("Формат файла не поддерживается.")
    name = f"{uid()}{source.suffix.lower()}"
    with TemporaryDirectory(dir=folder) as directory:
        staged = Path(directory) / name
        shutil.copyfile(source, staged)
        staged.rename(folder / name)
    return name


def generate_image(service, folder, state, shot=None):
    key, _model, _limit = chat_config(service.db, service.vault)
    width, height = {"16:9": (1536, 864), "9:16": (864, 1536), "1:1": (1024, 1024)}[state["aspect"]]
    headers = {"Authorization": "Bearer " + key}
    payload = {"model": IMAGE_MODEL, "size": f"{width}x{height}", "quality": "medium", "output_format": "png"}
    references = []
    if shot is None:
        prompt = f"Создай обложку для проекта {state['title']}. Оставь место для заголовка.\n"
        prompt += str(state["brief"]) + "\n" + state["promo"]
    else:
        prompt = shot_prompt(state, shot, "OpenAI GPT Image")[0]
        for collection, card in linked_cards(state, shot):
            if card.get("reference") and (collection != "characters" or card.get("locked")):
                references.extend(media_path(folder, name) for name in card.get("references", [card["reference"]]))
    payload["prompt"] = prompt[:30_000]
    try:
        with ExitStack() as stack:
            if references:
                distinct = list(dict.fromkeys(references))
                if len(distinct) > 16:
                    raise ValueError("Для одного кадра выберите карточки с не более чем 16 референсами.")
                files = [("image[]", (path.name, stack.enter_context(path.open("rb"))))
                         for path in distinct]
                result = service.http.json("POST", "https://api.openai.com/v1/images/edits", service="OpenAI",
                                           headers=headers, data=payload, files=files, timeout=(8, 180))
            else:
                result = service.http.json("POST", "https://api.openai.com/v1/images/generations", service="OpenAI",
                                           headers=headers, json=payload, timeout=(8, 180))
    except APIError as error:
        raise ValueError(str(error)) from None
    try:
        content = base64.b64decode(result["data"][0]["b64_json"], validate=True)
    except (ValueError, KeyError, TypeError, IndexError):
        raise ValueError("OpenAI не вернул изображение.") from None
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("От OpenAI получен неподдерживаемый формат изображения.")
    name = f"{uid()}.png"
    with (folder / name).open("xb") as stream:
        stream.write(content)
    return name


def local_quality(path, directory, aspect=None):
    metadata = probe(path, directory)
    run(program(directory, "ffmpeg.exe"), ["-v", "error", "-xerror", "-protocol_whitelist", "file",
                                           "-i", path, "-f", "null", "-"], timeout=180)
    width, height = metadata["width"], metadata["height"]
    target = SIZES.get(aspect)
    details = []
    if target and width and height and abs(width / height - target[0] / target[1]) > 0.02:
        details.append(f"Пропорции {width}×{height} отличаются от проекта {aspect}.")
    if path.suffix.lower() in VIDEO_SUFFIXES and not metadata.get("audio"):
        details.append("Звуковая дорожка отсутствует.")
    result = f"Декодирование прошло. Размер {width}×{height}."
    if seconds := metadata.get("seconds"):
        result += f" Длительность {seconds:.2f} с."
    return " ".join([result, *details])


def subtitle_time(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def export_animatic(folder, state, directory, *, subset="film"):
    shots = state["shots"]
    if subset == "trailer":
        shots = [shot for shot in shots if shot["trailer"]]
    elif subset == "teaser":
        shots = [shot for shot in shots if shot["trailer"]][:3]
    if not shots:
        raise ValueError("Добавьте кадры. Для трейлера и тизера отметьте кадры в раскадровке.")
    sources = [media_path(folder, shot["clip"] or shot["active"]) for shot in shots]
    ffmpeg = program(directory, "ffmpeg.exe")
    width, height = SIZES[state["aspect"]]
    fps = state["fps"]
    total = sum(shot["seconds"] for shot in shots)
    name = f"{subset}-{uid()}.mp4"
    with TemporaryDirectory(dir=folder) as temporary:
        root = Path(temporary)
        segments = []
        for index, (shot, source) in enumerate(zip(shots, sources)):
            path = root / f"{index:04}.mp4"
            options = ["-loop", "1", "-framerate", fps] if source.suffix in IMAGE_SUFFIXES else []
            filters = (f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration={shot['seconds']}")
            run(ffmpeg, ["-v", "error", *options, "-protocol_whitelist", "file", "-i", source, "-t", shot["seconds"], "-an", "-vf", filters,
                         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", path], timeout=180)
            segments.append(f"file '{path.name}'")
        listfile = root / "concat.txt"
        listfile.write_text("\n".join(segments), encoding="utf-8")
        args = ["-v", "error", "-f", "concat", "-safe", "1", "-protocol_whitelist", "file", "-i", listfile]
        audio = [clip for clip in state["clips"] if clip["track"] != "Субтитры" and clip["file"]]
        subtitle_cues = []
        filters = []

        def append_audio(source, seek, offset, length):
            args.extend(["-ss", f"{seek:.3f}", "-protocol_whitelist", "file", "-i", source])
            index = len(filters) + 1
            filters.append(f"[{index}:a:0]atrim=duration={length:.6f},asetpts=PTS-STARTPTS,"
                           f"adelay={round(offset * 1000)}:all=1[a{index}]")

        tracks = {span["id"]: span["start"] for span in video_track(state)}
        start = 0.0
        # Map each timeline event to its intersections with the selected video ranges.
        for shot, source in zip(shots, sources):
            if shot["clip"] and state.get("keep_clip_audio") and probe(source, directory)["audio"]:
                append_audio(source, 0, start, shot["seconds"])
            original = tracks[shot["id"]]
            finish = original + shot["seconds"]
            for clip in state["clips"]:
                left, right = max(original, clip["start"]), min(finish, clip["start"] + clip["seconds"])
                if left >= right:
                    continue
                offset, length = start + left - original, right - left
                if clip["track"] == "Субтитры" and clip["text"]:
                    subtitle_cues.append((offset, offset + length, clip["text"]))
                elif clip in audio:
                    append_audio(media_path(folder, clip["file"]), left - clip["start"], offset, length)
            start += shot["seconds"]
        if filters:
            inputs = "".join(f"[a{k}]" for k in range(1, len(filters) + 1))
            graph = ";".join([*filters, inputs + f"amix=inputs={len(filters)}:duration=longest,apad[out]"])
            args += ["-filter_complex", graph, "-map", "0:v", "-map", "[out]", "-c:a", "aac"]
        result = root / name
        run(ffmpeg, [*args, "-t", f"{total:.3f}", "-c:v", "copy", "-movflags", "+faststart", result], timeout=180)
        local_quality(result, directory, state["aspect"])
        result.rename(folder / name)
        if subtitle_cues:
            entries = [f"{i}\n{subtitle_time(left)} --> {subtitle_time(right)}\n{text}\n"
                       for i, (left, right, text) in enumerate(sorted(subtitle_cues), 1)]
            (folder / name).with_suffix(".srt").write_text("\n".join(entries), encoding="utf-8")
    return name
