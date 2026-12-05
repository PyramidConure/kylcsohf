"""Image generation through the OpenAI Image API and Google Interactions API."""

import base64
from contextlib import ExitStack

from .chat import KEY_NAME

OPENAI_IMAGE_MODEL = "gpt-image-2.6-sunburst"
LEGACY_IMAGE_MODEL = "gpt-image-2.5-flare"
NANO_BANANA_MODEL = "gemini-nano-banana-2.1"
GEMINI_KEY = "studio/gemini"
IMAGE_PROVIDERS = {"openai": "ChatGPT · OpenAI", "gemini": "Nano Banana 2.1"}
IMAGE_KEY_NAMES = {"openai": KEY_NAME, "gemini": GEMINI_KEY}
IMAGE_KEY_LABELS = {"openai": "OpenAI", "gemini": "Gemini"}
IMAGE_REFERENCE_LIMITS = {"openai": 16, "gemini": 14}
GEMINI_REFERENCE_BYTES = 12_000_000
REFERENCE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def image_key(vault, provider):
    provider = provider or "openai"
    key = vault.get(IMAGE_KEY_NAMES[provider])
    if not key:
        raise ValueError(f"Добавьте {IMAGE_KEY_LABELS[provider]} API-ключ в «Настройки → ИИ-чат».")
    return key


def validate_api_key(service, key):
    if len(key) < 20 or any(character.isspace() for character in key):
        raise ValueError(f"Проверьте ключ {service}. Он должен быть без пробелов и переносов строки.")


def validate_image_references(provider, references):
    limit = IMAGE_REFERENCE_LIMITS[provider]
    if len(references) > limit:
        raise ValueError(f"Выбрано {len(references)} изображений. Для {IMAGE_PROVIDERS[provider]} выберите до {limit}.")
    if provider == "gemini" and sum(path.stat().st_size for path in references) > GEMINI_REFERENCE_BYTES:
        raise ValueError("Для Nano Banana уменьшите общий размер выбранных изображений до 12 МБ.")


def openai_image(http, key, prompt, references, aspect, resolution, *, legacy=False):
    sizes = {
        "16:9": {"HD": (1536, 864), "1080p": (1920, 1088), "4K": (3840, 2160)},
        "9:16": {"HD": (864, 1536), "1080p": (1088, 1920), "4K": (2160, 3840)},
        "1:1": {"HD": (1024, 1024), "1080p": (1280, 1280), "4K": (2048, 2048)},
    }
    width, height = sizes[aspect]["HD" if legacy else resolution]
    headers = {"Authorization": "Bearer " + key}
    payload = {"model": LEGACY_IMAGE_MODEL if legacy else OPENAI_IMAGE_MODEL,
               "size": f"{width}x{height}", "quality": "medium" if legacy else "high",
               "output_format": "png", "prompt": prompt}
    validate_image_references("openai", references)
    with ExitStack() as stack:
        if references:
            files = [("image[]", (path.name, stack.enter_context(path.open("rb")), REFERENCE_MIME[path.suffix.lower()]))
                     for path in references]
            result = http.json("POST", "https://api.openai.com/v1/images/edits", service="OpenAI",
                               headers=headers, data=payload, files=files, timeout=(8, 360))
        else:
            result = http.json("POST", "https://api.openai.com/v1/images/generations", service="OpenAI",
                               headers=headers, json=payload, timeout=(8, 360))
    try:
        return result["data"][0]["b64_json"]
    except (KeyError, TypeError, IndexError):
        raise ValueError("OpenAI не вернул изображение.") from None


def nano_banana_image(http, key, prompt, references, aspect, resolution):
    validate_image_references("gemini", references)
    inputs = [{"type": "text", "text": prompt}]
    for path in references:
        inputs.append({"type": "image", "mime_type": REFERENCE_MIME[path.suffix.lower()],
                       "data": base64.b64encode(path.read_bytes()).decode("ascii")})
    headers = {"x-goog-api-key": key, "Api-Revision": "2026-05-20"}
    result = http.json("POST", "https://generativelanguage.googleapis.com/v1beta/interactions",
                       service="Nano Banana", headers=headers, timeout=(8, 360),
                       json={"model": NANO_BANANA_MODEL, "input": inputs, "store": False,
                             "response_format": {"type": "image", "mime_type": "image/png", "aspect_ratio": aspect,
                                                 "image_size": {"HD": "1K", "1080p": "2K", "4K": "4K"}[resolution]}})
    if result.get("status") == "completed":
        for step in reversed(result.get("steps") or []):
            if step.get("type") == "model_output":
                for content in reversed(step.get("content") or []):
                    if content.get("type") == "image" and isinstance(content.get("data"), str):
                        return content["data"]
    raise ValueError("Nano Banana не вернул готовое изображение. Проверьте промт и доступ модели в Google AI Studio.")
