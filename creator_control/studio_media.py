"""Local media checks and intermediate MP4 export for the film project."""

import base64
import json
import shutil
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from .film_audio import AudioSlice, mix_audio
from .studio import (CHARACTER_IMAGE_SOURCES, JOB_NAMES, REFERENCE_JOB_GROUPS, character_reference_prompt, find_item,
                     linked_cards, location_reference_prompt, reference_files, shot_prompt)
from .studio_images import image_key, nano_banana_image, openai_image
from .studio_store import uid, video_track
from .tools import probe, program, run

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm"}
AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
SIZES = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (960, 960)}
FILM_SIZES = {
    "HD": SIZES,
    "1080p": {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)},
    "4K": {"16:9": (3840, 2160), "9:16": (2160, 3840), "1:1": (2160, 2160)},
}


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


@contextmanager
def imported_reference_files(folder, sources):
    """Keep the batch only if the caller successfully attaches it to the project."""
    names = []
    try:
        for source in sources:
            names.append(import_media(folder, source, IMAGE_SUFFIXES))
        yield names
    except Exception:
        for name in names:
            with suppress(OSError):
                (folder / name).unlink(missing_ok=True)
        raise


def generate_image(service, folder, state, shot=None, *, provider=None, resolution=None, custom_prompt="",
                   reference_names=()):
    key = image_key(service.vault, provider)
    level = resolution or state.get("resolution", "HD")
    references = [media_path(folder, name) for name in reference_names]
    if shot is None:
        prompt = f"Создай обложку для проекта {state['title']}. Оставь место для заголовка.\n"
        prompt += str(state["brief"]) + "\n" + state["promo"]
    else:
        prompt = shot_prompt(state, shot, "OpenAI GPT Image")[0]
        for collection, card in linked_cards(state, shot):
            if collection != "characters" or card.get("locked"):
                references.extend(media_path(folder, name) for name in reference_files(card))
    prompt = (custom_prompt.strip() or prompt)[:30_000]
    distinct = list(dict.fromkeys(references))
    if provider == "gemini":
        encoded = nano_banana_image(service.http, key, prompt, distinct, state["aspect"], level)
    else:
        encoded = openai_image(service.http, key, prompt, distinct, state["aspect"], level, legacy=provider is None)
    try:
        content = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise ValueError("Сервис вернул повреждённое изображение.") from None
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix = ".png"
    elif content.startswith(b"\xff\xd8\xff"):
        suffix = ".jpg"
    elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        suffix = ".webp"
    else:
        raise ValueError("Сервис вернул неподдерживаемый формат изображения.")
    name = f"{uid()}{suffix}"
    with (folder / name).open("xb") as stream:
        stream.write(content)
    return name


def complete_card_reference(store, service, job):
    """Run a claimed image task and attach its result to a library card."""
    identifier = job["project_id"]
    output = None
    try:
        payload = json.loads(job["payload"])
        revision, state = store.project(identifier)
        group = REFERENCE_JOB_GROUPS[job["kind"]]
        is_location = group == "locations"
        card = find_item(state[group], payload["location" if is_location else "character"])
        refs = reference_files(card)
        folder = project_folder(store.db, identifier)
        prompt = payload["prompt"]
        source = payload.get("source")
        attachments = ()
        if source is None:
            build_prompt = location_reference_prompt if is_location else character_reference_prompt
            prompt = prompt or build_prompt(state, card)
            attachments = refs[:1] if payload.get("use_primary") else ()
        elif source not in CHARACTER_IMAGE_SOURCES or not prompt.strip():
            raise ValueError("У запроса нет источника или текста. Соберите его заново из карточки.")
        elif source == "reference":
            selected = payload.get("reference_files", [payload.get("reference_file")])
            if not isinstance(selected, list) or not selected or any(
                    not isinstance(name, str) or name not in refs for name in selected):
                raise ValueError("Один из референсов больше не привязан к карточке. Выберите изображения заново.")
            attachments = list(dict.fromkeys(selected))
        image_state = state if is_location else state | {"aspect": "1:1"}
        name = generate_image(service, folder, image_state, provider=payload["provider"],
                              resolution=payload["resolution"], custom_prompt=prompt, reference_names=attachments)
        output = folder / name
        card.update(reference=refs[0] if refs else name, references=[*refs, name])
        store.complete(job, revision, state, f"Готово · {JOB_NAMES[job['kind']]}")
    except Exception as error:
        if output:
            with suppress(OSError):
                output.unlink(missing_ok=True)
        reason = str(error) if isinstance(error, (ValueError, OSError)) else "Не удалось создать изображение для карточки."
        store.fail(job["id"], reason)
        raise ValueError(reason) from None
    return output


def local_quality(path, directory, aspect=None):
    metadata = probe(path, directory)
    duration = metadata.get("seconds") or 0
    run(program(directory, "ffmpeg.exe"), ["-v", "error", "-xerror", "-protocol_whitelist", "file",
                                           "-i", path, "-f", "null", "-"], timeout=max(180, round(duration * 5 + 60)))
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


def write_chapters(path, sections):
    def escape(value):
        text = " ".join(value.splitlines())
        for letter in ("\\", "=", ";", "#"):
            text = text.replace(letter, "\\" + letter)
        return text

    chapters = []
    for title, start, end in sections:
        if chapters and chapters[-1][0] == title:
            chapters[-1] = (title, chapters[-1][1], end)
        else:
            chapters.append((title, start, end))
    path.write_text(";FFMETADATA1\n" + "".join(
        f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={round(start * 1000)}\nEND={round(end * 1000)}\n"
        f"title={escape(title or 'Сцена без названия')}\n" for title, start, end in chapters
    ), encoding="utf-8")


def export_animatic(folder, state, directory, *, subset="film", scene_name=None):
    shots = state["shots"]
    if subset == "trailer":
        shots = [shot for shot in shots if shot["trailer"]]
    elif subset == "teaser":
        shots = [shot for shot in shots if shot["trailer"]][:3]
    elif subset == "scene":
        shots = [shot for shot in shots if shot["scene"] == scene_name]
    if not shots:
        raise ValueError("В выбранной части фильма нет кадров.")
    sources = []
    for shot in shots:
        try:
            sources.append(media_path(folder, shot["clip"] or shot["active"]))
        except ValueError:
            raise ValueError(f"Добавьте файл кадра «{shot['name']}» перед сборкой фильма.") from None
    ffmpeg = program(directory, "ffmpeg.exe")
    resolution = state.get("resolution", "HD")
    width, height = FILM_SIZES[resolution][state["aspect"]]
    fps = state["fps"]
    name = f"{subset}-{uid()}.mp4"
    with TemporaryDirectory(dir=folder) as temporary:
        root = Path(temporary)
        segments = []
        clips = state["clips"]
        audio_events, subtitle_cues, sections = [], [], []
        tracks = {span["id"]: span["start"] for span in video_track(state)}
        rendered_frames = 0
        for index, (shot, source) in enumerate(zip(shots, sources)):
            path = root / f"{index:04}.mp4"
            original = tracks[shot["id"]]
            finish = original + shot["seconds"]
            frames = max(1, round(finish * fps) - round(original * fps))
            start = rendered_frames / fps
            rendered_frames += frames
            output_end = rendered_frames / fps
            length = frames / fps
            options = ["-loop", "1", "-framerate", fps] if source.suffix in IMAGE_SUFFIXES else []
            filters = (f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop={frames}")
            run(ffmpeg, ["-v", "error", *options, "-protocol_whitelist", "file", "-i", source,
                         "-frames:v", frames, "-an", "-vf", filters, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                         "-preset", "fast", "-crf", 18, path], timeout=max(180, round(length * 20 + 60)))
            segments.append(f"file '{path.name}'\nduration {length:.9f}")
            sections.append((shot["scene"], start, output_end))
            if shot["clip"] and state.get("keep_clip_audio") and probe(source, directory)["audio"]:
                audio_events.append(AudioSlice(source, 0, start, length))
            for clip in clips:
                left, right = max(original, clip["start"]), min(finish, clip["start"] + clip["seconds"])
                if left >= right:
                    continue
                offset = start + left - original
                audible = min(right - left, output_end - offset)
                if audible <= 0:
                    continue
                if clip["track"] == "Субтитры" and clip["text"]:
                    subtitle_cues.append((offset, offset + audible, clip["text"]))
                elif clip["file"] and clip["track"] != "Субтитры":
                    audio_events.append(AudioSlice(media_path(folder, clip["file"]), left - clip["start"], offset, audible))
        total = rendered_frames / fps
        listfile = root / "concat.txt"
        listfile.write_text("\n".join(segments), encoding="utf-8")
        concat = ["-f", "concat", "-safe", "1", "-protocol_whitelist", "file", "-i"]
        args = ["-v", "error", *concat, listfile]
        maps = ["-map", "0:v:0"]
        audio = mix_audio(ffmpeg, root, audio_events, total)
        if audio:
            args += [*concat, audio]
            maps += ["-map", "1:a:0", "-af", "alimiter=limit=0.95:level=0:latency=1", "-c:a", "aac", "-b:a", "192k"]
        if subset in {"film", "scene"} and any(title for title, _, _ in sections):
            metadata = root / "chapters.txt"
            write_chapters(metadata, sections)
            args += ["-f", "ffmetadata", "-i", metadata]
            maps += ["-map_chapters", "2" if audio else "1"]
        result = root / name
        run(ffmpeg, [*args, *maps, "-t", f"{total:.6f}", "-c:v", "copy", "-movflags", "+faststart", result],
            timeout=max(180, round(total * 5 + 60)))
        local_quality(result, directory, state["aspect"])
        result.rename(folder / name)
        if subtitle_cues:
            entries = [f"{i}\n{subtitle_time(left)} --> {subtitle_time(right)}\n{text}\n"
                       for i, (left, right, text) in enumerate(sorted(subtitle_cues), 1)]
            (folder / name).with_suffix(".srt").write_text("\n".join(entries), encoding="utf-8")
    return name
