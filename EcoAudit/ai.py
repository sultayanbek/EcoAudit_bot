"""Работа с ИИ (Google Gemini): распознавание фото и ответы на вопросы по базе знаний."""
import asyncio
import json
import logging
import os

from google import genai
from google.genai import types

from kb import MATERIALS

# Модели по порядку: первая — основная (быстрая), остальные — запасные, если первая перегружена.
MODELS = [m.strip() for m in (os.getenv("GEMINI_MODEL") or
          "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.8-flash").split(",") if m.strip()]
MODEL = MODELS[0]
TIMEOUT_SEC = 25  # дольше одна модель не ждём — переходим к следующей

_client = None


def client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return _client


async def _generate(contents, config: types.GenerateContentConfig) -> str:
    """Запрос к Gemini: пробует модели по очереди, пока одна не ответит."""
    last_error = None
    for model in MODELS:
        try:
            resp = await asyncio.wait_for(
                client().aio.models.generate_content(model=model, contents=contents, config=config),
                timeout=TIMEOUT_SEC,
            )
            return resp.text or ""
        except Exception as e:  # перегрузка (503), таймаут, лимит и т.п.
            logging.warning("Модель %s не ответила: %s", model, str(e)[:150])
            last_error = e
    raise last_error


def _materials_list() -> str:
    return "\n".join(f"- {mid}: {m['name']} — например: {m['examples']}" for mid, m in MATERIALS.items())


PHOTO_PROMPT = """Ты эксперт по сортировке отходов в Алматы.
На фото один или несколько предметов (упаковка, отходы). Найди каждый предмет и определи его материал.

Материал выбирай СТРОГО из этого списка (пиши только id):
{materials}
- unknown: не удаётся определить

Правила:
- Если видна маркировка (цифра в треугольнике, буквы PET, PP, HDPE и т.п.) — опирайся на неё.
- Если маркировки не видно, определи по внешнему виду и честно снизь уверенность.
- Крышку бутылки считай отдельным предметом, только если она отдельно видна.
- Если на фото нет отходов или упаковки — верни пустой список.

Верни только JSON такого вида:
{{"items": [{{"name": "короткое название предмета по-русски", "material_id": "id из списка", "confidence": число от 0 до 1, "reason": "одно короткое предложение, почему так решил"}}]}}"""


QA_PROMPT = """Ты эко-помощник в Telegram-боте по сортировке отходов в Алматы. Ты уже в середине разговора.

Как отвечать:
- Сразу отвечай по существу. НЕ здоровайся и НЕ представляйся, не повторяй, что помогаешь с сортировкой.
  Поздоровайся коротко только если сообщение — это само приветствие (например, «Здравствуйте»),
  и сразу подскажи: можно прислать фото упаковки или задать вопрос.
- Учитывай контекст разговора ниже: если пользователь спрашивает «а что это?» или «а крышку куда?»,
  речь идёт о том, что было на последнем фото или в прошлых сообщениях.
- Факты о материалах и правилах бери ТОЛЬКО из базы знаний. Если в базе нет ответа, честно скажи,
  что точно не знаешь, и посоветуй уточнить в пункте приёма. Ничего не выдумывай.
- Если вопрос совсем не про отходы — одной фразой скажи, что с этим не поможешь.
- По-русски, коротко: 1–4 предложения, без markdown-разметки.

База знаний (материалы и правила подготовки):
{kb}

Контекст разговора:
{context}

Сообщение пользователя: {question}"""


def parse_items(text: str) -> list[dict]:
    """Разбирает JSON-ответ модели и проверяет его (защита от ошибок ИИ)."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    items = []
    for it in (data.get("items") or [])[:10]:
        if not isinstance(it, dict):
            continue
        mid = it.get("material_id")
        if mid not in MATERIALS:
            mid = "unknown"
        try:
            conf = float(it.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        items.append({
            "name": str(it.get("name") or "предмет")[:60],
            "material_id": mid,
            "confidence": max(0.0, min(1.0, conf)),
            "reason": str(it.get("reason") or "")[:200],
        })
    return items


async def recognize(image: bytes, mime_type: str = "image/jpeg") -> list[dict]:
    """Функция 1: определяет предметы и их материал по фото."""
    text = await _generate(
        [types.Part.from_bytes(data=image, mime_type=mime_type), PHOTO_PROMPT.format(materials=_materials_list())],
        types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1),
    )
    return parse_items(text)


async def answer(question: str, context: str = "") -> str:
    """Отвечает на вопрос пользователя по базе знаний с учётом контекста разговора."""
    kb = json.dumps(MATERIALS, ensure_ascii=False, indent=1)
    text = await _generate(
        QA_PROMPT.format(kb=kb, context=context or "(разговор только начался)", question=question[:1000]),
        types.GenerateContentConfig(temperature=0.3),
    )
    return text.strip() or "Не получилось ответить, попробуй переформулировать вопрос."
