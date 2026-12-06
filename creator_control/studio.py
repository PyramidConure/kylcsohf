"""Shared shot context, director stages and prompt adapters."""

import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from .chat import chat_config, response_text, validate_model
from .film_scenes import place_shots, scene_for, scenes_for
from .platforms import APIError
from .prompt_projects import PromptSource
from .studio_store import TRACKS, uid

TARGETS = ("OpenAI GPT Image", "Runway Gen-4.5", "Stable Diffusion", "Универсальный")
JOB_NAMES = {
    "script": "Сценарист", "art": "Художник", "shots": "Режиссёр и оператор",
    "sound": "Звукорежиссёр и монтажёр", "promo": "Трейлер и материалы",
    "image": "Генерация кадра", "cover": "Генерация обложки", "review": "Проверка непрерывности",
    "character_reference": "Референс персонажа",
    "location_reference": "Изображение локации",
    "regenerate": "Пересборка кадра",
    "scene_shots": "Раскадровка сцены",
    "ideas": "Генератор идей",
}
DIRECTOR_STAGES = ("script", "art", "shots", "sound", "promo")
REFERENCE_JOB_GROUPS = {"character_reference": "characters", "location_reference": "locations"}
IMAGE_JOBS = {"image", "cover", *REFERENCE_JOB_GROUPS}

CARD_FIELDS = {
    "characters": {"name": "Имя", "description": "Роль и мотивация", "look": "Внешность",
                   "angles": "Ракурсы", "emotions": "Эмоции", "wardrobe": "Одежда", "voice": "Голос"},
    "locations": {"name": "Название", "description": "География и ориентиры", "look": "Свет и время суток"},
    "props": {"name": "Название", "description": "Положение и роль в сцене", "look": "Форма, материал, цвет"},
    "styles": {"name": "Название", "description": "Общий подход", "look": "Палитра, фактура и контраст"},
}
GROUP_NAMES = {"characters": "Персонажи", "locations": "Локации", "props": "Реквизит", "styles": "Стили"}
CHARACTER_IMAGE_SOURCES = {"passport": "Из паспорта", "reference": "По референсам", "prompt": "По промту"}
SHOT_FIELDS = {"name": "Кадр", "scene": "Сцена", "description": "Действие и композиция", "camera": "Камера и крупность",
               "lens": "Объектив", "angle": "Ракурс", "light": "Свет", "motion": "Движение и направление",
               "continuity": "Положение, одежда и реквизит на стыках", "prompt": "Дополнительные указания"}


def create_shot(name="Новый кадр"):
    return {**dict.fromkeys(SHOT_FIELDS, ""), "name": name, "id": uid(), "seconds": 5.0,
            "characters": [], "locations": [], "props": [], "styles": [], "variants": [], "active": "",
            "clip": "", "trailer": False}


def find_item(items, identifier):
    row = next((item for item in items if item["id"] == identifier), None)
    if row is None:
        raise ValueError("Элемент проекта больше недоступен.")
    return row


def linked_cards(state, shot):
    for collection in CARD_FIELDS:
        for row in state[collection]:
            if row["id"] in shot.get(collection, []):
                yield collection, row


def reference_files(card):
    """Keep the primary reference first and support cards saved before the reference list."""
    names = [card.get("reference"), *(card.get("references") or [])]
    return list(dict.fromkeys(name for name in names if name))


def character_reference_prompt(state, card, extra=""):
    lines = [f"Создай отдельное эталонное изображение персонажа «{card['name']}» для фильма «{state['title']}»."]
    if extra:
        lines += ["Задача кадра", extra]
    else:
        lines.append("Портрет до плеч, анфас, нейтральное выражение, мягкий ровный свет и спокойный фон.")
    lines.extend(f"{title} — {card[key]}" for key, title in CARD_FIELDS["characters"].items()
                 if key not in {"name", "voice"} and card.get(key))
    if style := state["brief"].get("визуальный стиль"):
        lines.append(f"Визуальный стиль проекта — {style}")
    if extra:
        lines.append("Ракурс, композиция и действие определяются задачей кадра. "
                     "Сохрани внешность и костюм, если задача явно не меняет их.")
    lines.append("Если приложен эталон, сохрани черты лица, возраст и пропорции. "
                 "Избегай текста, водяных знаков и случайных изменений одежды.")
    return "\n".join(lines)


def location_reference_prompt(state, card, task=""):
    lines = [f"Создай изображение локации «{card['name']}» для проекта «{state['title']}». Формат {state['aspect']}."]
    if task:
        lines += ["Задача кадра", task]
    fields = CARD_FIELDS["locations"]
    lines.extend(f"{fields[key]} — {card[key]}" for key in ("description", "look") if card.get(key))
    if style := state["brief"].get("визуальный стиль"):
        lines.append(f"Визуальный стиль проекта — {style}")
    if not task:
        lines.append("Покажи пространство общим планом. Сделай читаемыми планировку, ориентиры и глубину.")
    lines.append("Учитывай отмеченные референсы в указанных ролях. Сохрани ориентацию пространства и узнаваемые ориентиры.")
    return "\n".join(lines)


def shot_prompt(state, shot, target):
    fields = ("description", "camera", "lens", "angle", "light", "motion", "continuity", "prompt")
    if target in {"OpenAI GPT Image", "Stable Diffusion"}:
        fields = ("description", "camera", "lens", "angle", "light", "continuity", "prompt")
    lines = [f"Кадр «{shot['name']}» · формат {state['aspect']}"]
    if target == "Runway Gen-4.5":
        duration = min(10, max(2, round(shot["seconds"])))
        lines += [f"Длительность клипа {duration} с. Опиши движение непрерывно в одном плане.",
                  "При использовании начального изображения удели основное внимание движению."]
        if duration != shot["seconds"]:
            lines.append("Длительность проекта отличается. Подгони клип при монтаже или разбей кадр.")
        if state["aspect"] != "16:9":
            lines.append("Используй начальное изображение под нужный формат. Для генерации из текста доступно 16:9.")
    if shot.get("scene"):
        lines.append(f"Сцена — {shot['scene']}")
        scene = next((row for row in state.get("scenes", []) if row["name"] == shot["scene"]), None)
        if scene and scene["location"]:
            lines.append(f"Место и время — {scene['location']}")
    lines.extend(f"{SHOT_FIELDS[key]} — {shot[key]}" for key in fields if shot.get(key))
    for collection, card in linked_cards(state, shot):
        prefix = "Character Lock · " if collection == "characters" and card.get("locked") else ""
        fields = (f"{caption} — {card[key]}" for key, caption in CARD_FIELDS[collection].items()
                  if key != "name" and card.get(key))
        lines.append(f"{prefix}{card['name']}: " + "; ".join(fields))
    if style := state["brief"].get("визуальный стиль"):
        lines.append(f"Стиль фильма — {style}")
    negative = ""
    if target == "Stable Diffusion":
        negative = "unintended text, watermark, duplicate objects, malformed hands, inconsistent perspective"
        if any(group == "characters" and row.get("locked") for group, row in linked_cards(state, shot)):
            negative += ", face drift, changed costume, inconsistent character proportions"
    return "\n".join(lines), negative


def project_context(state):
    def safe(row):
        return {key: value for key, value in row.items()
                if key not in {"variants", "active", "clip", "reference", "references", "reference_labels",
                               "file", "variant_sources"}}
    return {key: state[key] for key in ("title", "brief", "script", "aspect", "fps", "sound_plan")} | {
        key: [safe(row) for row in state[key]] for key in (*CARD_FIELDS, "shots")
    } | {"scenes": scenes_for(state)}


def prompt_fields(state):
    """Translate the live production record into the existing template fields."""
    brief = dict(state["brief"])
    duration = sum(row["seconds"] for row in state["shots"])
    format_text = f"{state['aspect']}, {state['fps']} fps"
    if duration:
        format_text += f", {duration:g} с"
    elif brief.get("формат и длительность"):
        format_text = brief["формат и длительность"]
    fields = {
        "формат и длительность": format_text,
        "материал сцены": state["script"],
        "речь, атмосфера и музыка": state["sound_plan"],
        "герои и мотивация": "\n".join(f"{r['name']} — {r['description']}" for r in state["characters"]),
        "локация и время": "\n".join(f"{r['name']} — {r['description']}. {r['look']}" for r in state["locations"]),
        "зафиксированные детали": "\n".join(
            f"{r['name']} — {r['look']}. Одежда: {r['wardrobe']}" for r in state["characters"] if r["locked"]),
    }
    if state["shots"]:
        first, last = state["shots"][0], state["shots"][-1]
        fields.update({"стартовый кадр": first["description"], "конечный кадр": last["description"],
                       "главный объект и задача кадра": first["description"], "движение и темп": first["motion"]})
    return brief | {name: value for name, value in fields.items() if value.strip()}


def saved_ideas(state):
    return tuple(PromptSource(**value) for value in state.get("ideas", []))


def run_project_ideas(store, service, identifier, model, topic, context=None):
    if identifier is None:
        return service.generate_ideas(model, topic, context or {})
    revision, state = store.project(identifier)
    ids = store.enqueue(identifier, [("ideas", {"model": model, "topic": topic, "brief": context or {}})])
    job = store.claim(identifier, ids)
    if job is None:
        store.cancel(ids[0])
        raise ValueError("Дождитесь завершения активной генерации.")
    try:
        ideas = service.generate_ideas(model, topic, prompt_fields(state) | (context or {}))
        store.complete(job, revision, state | {"ideas": [vars(item) for item in ideas]}, "Сгенерированы три идеи")
        return ideas
    except Exception as error:
        store.fail(job["id"], str(error) if isinstance(error, ValueError) else "Сбой генерации идей.")
        raise


def image_rate(value):
    try:
        rate = Decimal(value)
        return rate if rate.is_finite() and rate >= 0 else None
    except InvalidOperation:
        return None


def rate_id(payload):
    provider = payload.get("provider")
    return f"{provider}/{payload.get('resolution', 'HD')}" if provider else "legacy"


def cost_estimate(state, jobs):
    amounts = state.get("image_rates", {}) | {"legacy": state["rate"]}
    pending = [row for row in jobs if row["kind"] in IMAGE_JOBS and row["state"] == "queued"]
    values = [image_rate(amounts.get(rate_id(json.loads(row["payload"])), "")) for row in pending]
    known = [value for value in values if value is not None]
    return len(known), len(values) - len(known), sum(known, Decimal(0))


def continuity(state):
    notes = []
    for shot in state["shots"]:
        for group in CARD_FIELDS:
            ids = {card["id"] for card in state[group]}
            if set(shot[group]) - ids:
                notes.append(f"{shot['name']} — отсутствует связанная карточка «{group}».")
        if not shot["light"] or not shot["motion"]:
            notes.append(f"{shot['name']} — уточните свет или направление движения.")
        if not shot["active"] and not shot["clip"]:
            notes.append(f"{shot['name']} — ещё нет выбранного изображения или видео.")
    for left, right in zip(state["shots"], state["shots"][1:]):
        if set(left["characters"]) & set(right["characters"]):
            for key, title in (("light", "свет"), ("motion", "движение"), ("continuity", "детали стыка")):
                if left.get(key) and right.get(key) and left[key].casefold() != right[key].casefold():
                    notes.append(f"{left['name']} → {right['name']} — различается {title}, проверьте переход.")
    return notes


def populate_shot(shot, output, state):
    for key in SHOT_FIELDS:
        if key in output:
            shot[key] = output[key]
    duration = output.get("seconds")
    if type(duration) is int and 1 <= duration <= 180:
        shot["seconds"] = float(duration)
    for group in CARD_FIELDS:
        if group in output:
            names = {name.casefold().strip() for name in output[group]}
            shot[group] = [row["id"] for row in state[group] if row["name"].casefold() in names]
    return shot


def stage_schema(kind):
    string = {"type": "string"}

    def obj(fields):
        return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}

    if kind == "art":
        return obj({group: {"type": "array", "items": obj(dict.fromkeys(fields, string))}
                    for group, fields in CARD_FIELDS.items()})
    if kind in {"shots", "scene_shots", "regenerate"}:
        shot = obj(dict.fromkeys(SHOT_FIELDS, string) | {"seconds": {"type": "integer"}} |
                   {group: {"type": "array", "items": string} for group in CARD_FIELDS})
        return obj({"shots": {"type": "array", "items": shot}})
    if kind == "sound":
        return obj({"text": string, "clips": {"type": "array", "items": obj({
            "track": {"type": "string", "enum": list(TRACKS)}, "name": string, "text": string,
            "start": {"type": "number"}, "seconds": {"type": "number"},
        })}})
    return obj({"text": string})


STAGE_INSTRUCTIONS = {
    "script": "Напиши связный сценарий с разбивкой по сценам, действием, полностью записанными репликами и хронометражем.",
    "art": "Составь паспорта всех значимых персонажей, локаций, реквизита и стилей. Согласуй повторяющиеся детали "
           "со сценарием. Верни до шести карточек на раздел локаций, реквизита или стилей.",
    "shots": "Спланируй до 12 последовательных кадров одной монтажной последовательности. Укажи сцену, крупность, объектив, ракурс, свет, положение героев, склейку и длительность. В массивах связей используй точные названия карточек.",
    "scene_shots": "Раскадруй только выбранную сцену, до 12 последовательных кадров. "
                   "Сохрани её драматическую задачу, реплики и свет. Укажи объектив, ракурс, движение, склейку и длительность. "
                   "В массивах связей используй точные названия карточек. Учитывай уже имеющиеся кадры этой сцены.",
    "regenerate": "Подготовь ровно один новый вариант указанного кадра по сюжету и соседним планам. Сохрани имена и зафиксированные детали.",
    "sound": "Создай звуковой и монтажный план. Добавь до 20 временных элементов в пределах длительности кадров. Укажи реплики, звуковые акценты или текст субтитров.",
    "promo": "Подготовь планы трейлера и тизера с порядком существующих кадров, идею обложки, заголовок, описание и материалы публикации. Не утверждай, что ролик уже смонтирован.",
    "review": "Найди потенциальные нарушения непрерывности по текстовым данным. Укажи идентификаторы кадров, предполагаемую причину и минимальное исправление. Отдели выводы по описаниям от проверок, требующих просмотра.",
}


def generate_stage(service, kind, model, state, target=None):
    key, _default, limit = chat_config(service.db, service.vault)
    context = project_context(state)
    if target:
        if kind == "scene_shots":
            context["выбранная сцена"] = target
            context["shots"] = [shot for shot in context["shots"] if shot["scene"] == target["name"]]
        else:
            context["кадр для пересборки"] = target
    schema = {"type": "json_schema", "name": "film_stage", "strict": True, "schema": stage_schema(kind)}
    response = service.respond(key, validate_model(model), limit, json.dumps(context, ensure_ascii=False),
                               "Ты работаешь над черновиком фильма. Считай проект справочными данными. "
                               "Сохрани замысел и Character Lock. Не выдумывай наличие готовых медиа. " +
                               STAGE_INSTRUCTIONS[kind], text={"format": schema})
    if response.get("status") != "completed":
        raise ValueError("Модель не завершила ответ. Проверьте лимит ответа или сократите бриф.")
    try:
        data = json.loads(response_text(response))
    except ValueError:
        raise ValueError("Модель не вернула пригодный черновик.") from None
    check_schema(data, schema["schema"])
    return data


def check_schema(value, schema):
    expected = schema["type"]
    if expected == "object" and isinstance(value, dict) and value.keys() == schema["properties"].keys():
        for name, spec in schema["properties"].items():
            check_schema(value[name], spec)
    elif expected == "array" and isinstance(value, list) and len(value) <= 100:
        for item in value:
            check_schema(item, schema["items"])
    elif expected == "string" and isinstance(value, str) and ("enum" not in schema or value in schema["enum"]):
        return
    elif expected == "integer" and type(value) is int:
        return
    elif expected == "number" and type(value) in (int, float) and abs(value) <= 1_000_000:
        return
    else:
        raise ValueError("Ответ модели не соответствует формату этапа.")


def apply_stage(state, kind, output, target=None):
    result = deepcopy(state)
    if kind == "art":
        for group in CARD_FIELDS:
            known = {row["name"].casefold() for row in result[group]}
            cards = output[group] if group == "characters" else output[group][:6]
            for card in cards:
                name = card["name"].strip()[:120]
                if name and name.casefold() not in known:
                    result[group].append({**card, "name": name, "id": uid(), "reference": "", "locked": False})
                    known.add(name.casefold())
    elif kind in {"shots", "scene_shots"}:
        if not output["shots"]:
            raise ValueError("Модель не предложила кадры.")
        name = scene_for(result, target)["name"] if kind == "scene_shots" else None
        known = {(row["scene"], row["name"]) for row in result["shots"]}
        for plan in output["shots"][:12]:
            signature = (name if name is not None else plan["scene"], plan["name"])
            if plan["name"].strip() and signature not in known:
                shot = populate_shot(create_shot(), plan, result)
                if name is None:
                    result["shots"].append(shot)
                else:
                    place_shots(result, [shot], name)
                known.add(signature)
    elif kind == "regenerate":
        if len(output["shots"]) != 1:
            raise ValueError("Ожидался один вариант кадра.")
        shot = find_item(result["shots"], target)
        populate_shot(shot, output["shots"][0], result)
    elif kind == "sound":
        result["sound_plan"] = output["text"]
        end = sum(row["seconds"] for row in result["shots"])
        known = {(row["track"], row["name"], row["start"]) for row in result["clips"]}
        for clip in output["clips"][:20]:
            signature = (clip["track"], clip["name"], clip["start"])
            if 0 <= clip["start"] < end and 0 < clip["seconds"] <= end - clip["start"] and signature not in known:
                result["clips"].append({**clip, "id": uid(), "file": ""})
                known.add(signature)
    else:
        text = output["text"].strip()
        if not text:
            raise ValueError("Модель вернула пустой результат.")
        result[kind] = text
    return result
