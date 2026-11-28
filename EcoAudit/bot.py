"""EcoAudit Almaty — Telegram-бот.

Сценарий: фото упаковки -> ИИ определяет материал -> правила подготовки -> ближайшие пункты приёма
-> пользователь отмечает «Я сдал» -> личная статистика. Плюс ответы на вопросы по базе знаний.
"""
import asyncio
import logging
import os
from html import escape

from dotenv import load_dotenv

load_dotenv()  # читает ключи из файла .env до импорта модуля ИИ

from aiogram import Bot, Dispatcher, F  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.filters import Command, CommandStart  # noqa: E402
from aiogram.types import (  # noqa: E402
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

import ai  # noqa: E402
import stats  # noqa: E402
from kb import MATERIALS, nearest_points  # noqa: E402

logging.basicConfig(level=logging.INFO)

CONFIDENCE_OK = 0.6  # ниже этого порога бот просит уточнить материал

BTN_STATS = "📊 Моя статистика"
BTN_HELP = "❓ Помощь"

MAIN_KB = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📍 Отправить геолокацию", request_location=True)],
        [KeyboardButton(text=BTN_STATS), KeyboardButton(text=BTN_HELP)],
    ],
    resize_keyboard=True,
)

HELP_TEXT = (
    "♻️ <b>EcoAudit Almaty</b> — помогаю сортировать отходы.\n\n"
    "1. Пришли фото упаковки (можно несколько предметов сразу).\n"
    "2. Я определю материал и расскажу, как подготовить его к сдаче.\n"
    "3. Отправь геолокацию — покажу ближайшие пункты приёма.\n"
    "4. Сдал — нажми «Я сдал», и я посчитаю твою статистику.\n\n"
    "Ещё можно просто задать вопрос текстом, например: «Куда деть батарейки?»"
)

# Временное состояние пользователя: последние распознанные предметы и геолокация
state: dict[int, dict] = {}

dp = Dispatcher()


def user_state(user_id: int) -> dict:
    return state.setdefault(user_id, {"items": [], "location": None, "history": [], "last_photo": ""})


def build_context(st: dict) -> str:
    """Контекст для ИИ: что было на последнем фото и последние 3 вопроса-ответа."""
    parts = []
    if st["last_photo"]:
        parts.append("На последнем фото: " + st["last_photo"])
    for q, a in st["history"][-3:]:
        parts.append(f"Пользователь: {q}\nБот: {a}")
    return "\n\n".join(parts)


def short_name(mid: str) -> str:
    return MATERIALS[mid]["name"].split(" (")[0]


def material_keyboard(prefix: str) -> InlineKeyboardMarkup:
    """Кнопки для ручного выбора материала."""
    buttons = [InlineKeyboardButton(text=short_name(mid), callback_data=f"{prefix}:{mid}") for mid in MATERIALS]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_items(items: list[dict]) -> str:
    """Функция 2: правила подготовки для каждого найденного предмета."""
    lines = ["🔍 <b>Что я нашёл на фото:</b>\n"]
    for i, it in enumerate(items, 1):
        mid = it["material_id"]
        if mid == "unknown":
            lines.append(f"{i}. <b>{escape(it['name'])}</b> — материал не определён ❓\n")
            continue
        m = MATERIALS[mid]
        conf = round(it["confidence"] * 100)
        mark = "" if it["confidence"] >= CONFIDENCE_OK else " ⚠️ не уверен"
        lines.append(f"{i}. <b>{escape(it['name'])}</b> — {escape(m['name'])}")
        lines.append(f"   Уверенность: {conf}%{mark}")
        if it["reason"]:
            lines.append(f"   Почему: {escape(it['reason'])}")
        status = "♻️ Перерабатывается" if m["recyclable"] else "🚫 Обычно не перерабатывается"
        lines.append(f"   {status}")
        lines.append(f"   Как подготовить: {escape(m['prepare'])}\n")
    return "\n".join(lines)


def first_uncertain(items: list[dict]) -> int | None:
    for i, it in enumerate(items):
        if it["material_id"] == "unknown" or it["confidence"] < CONFIDENCE_OK:
            return i
    return None


def recyclable_ids(items: list[dict]) -> list[str]:
    return [it["material_id"] for it in items
            if it["material_id"] in MATERIALS and MATERIALS[it["material_id"]]["recyclable"]]


async def show_result(message: Message, user_id: int) -> None:
    st = user_state(user_id)
    items = st["items"]
    await message.answer(format_items(items))

    idx = first_uncertain(items)
    if idx is not None:
        await message.answer(
            f"Я не уверен насчёт предмета №{idx + 1} «{escape(items[idx]['name'])}». "
            "Сфотографируй маркировку крупнее или выбери материал сам:",
            reply_markup=material_keyboard(f"fix:{idx}"),
        )
        return

    if st["location"]:
        await send_points(message, user_id)
    elif recyclable_ids(items):
        await message.answer("📍 Отправь геолокацию кнопкой внизу — найду ближайшие пункты приёма.",
                             reply_markup=MAIN_KB)


async def send_points(message: Message, user_id: int) -> None:
    """Функция 3: ближайшие пункты приёма, которые принимают нужные материалы."""
    st = user_state(user_id)
    needed = set(recyclable_ids(st["items"]))
    if not needed:
        await message.answer("Эти предметы в пункты приёма не сдаются — выбрасывай их в общий мусор.")
        return
    lat, lon = st["location"]
    points = nearest_points(lat, lon, needed)
    if not points:
        names = ", ".join(short_name(m) for m in needed)
        await message.answer(f"В моей базе пока нет пунктов, которые принимают: {escape(names)}.")
        return

    lines = ["📍 <b>Ближайшие пункты приёма:</b>\n"]
    for i, p in enumerate(points, 1):
        accepts = ", ".join(short_name(m) for m in p["accepts"])
        url = f"https://www.google.com/maps/search/?api=1&query={p['lat']},{p['lon']}"
        lines.append(f"{i}. <b>{escape(p['name'])}</b> — {p['distance']:.1f} км")
        lines.append(f"   {escape(p['address'])}, {escape(p['hours'])}")
        lines.append(f"   Примут у тебя: {escape(accepts)}")
        lines.append(f'   <a href="{url}">Открыть на карте</a>\n')
    missing = needed - set().union(*(p["accepts"] for p in points))
    if missing:
        lines.append("Не нашёл рядом пунктов для: " + escape(", ".join(short_name(m) for m in missing)))

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Я сдал(а)", callback_data="done")]])
    await message.answer("\n".join(lines), reply_markup=kb, disable_web_page_preview=True)


@dp.message(CommandStart())
@dp.message(Command("help"))
async def on_start(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=MAIN_KB)


@dp.message(F.photo | (F.document & F.document.mime_type.startswith("image/")))
async def on_photo(message: Message, bot: Bot) -> None:
    await message.answer("🔍 Смотрю на фото…")
    if message.photo:
        file, mime = message.photo[-1], "image/jpeg"
    else:
        file, mime = message.document, message.document.mime_type
    data = (await bot.download(file)).read()
    try:
        items = await ai.recognize(data, mime)
    except Exception:
        logging.exception("Ошибка распознавания")
        await message.answer("😔 ИИ сейчас не отвечает. Попробуй ещё раз через минуту.")
        return

    st = user_state(message.from_user.id)
    if not items:
        st["items"] = []
        await message.answer(
            "Не вижу на фото упаковки или отходов. Сфотографируй предмет ближе или выбери материал сам:",
            reply_markup=material_keyboard("pick"),
        )
        return
    st["items"] = items
    st["last_photo"] = "; ".join(
        f"{it['name']} — {MATERIALS[it['material_id']]['name'] if it['material_id'] in MATERIALS else 'материал не определён'}"
        for it in items)
    await show_result(message, message.from_user.id)


@dp.callback_query(F.data.startswith("fix:"))
async def on_fix(call: CallbackQuery) -> None:
    """Пользователь сам уточнил материал предмета."""
    _, idx, mid = call.data.split(":")
    st = user_state(call.from_user.id)
    idx = int(idx)
    if idx < len(st["items"]) and mid in MATERIALS:
        st["items"][idx].update(material_id=mid, confidence=1.0, reason="материал выбран пользователем")
    await call.answer("Принято")
    await show_result(call.message, call.from_user.id)


@dp.callback_query(F.data.startswith("pick:"))
async def on_pick(call: CallbackQuery) -> None:
    mid = call.data.split(":")[1]
    if mid in MATERIALS:
        user_state(call.from_user.id)["items"] = [{
            "name": short_name(mid), "material_id": mid, "confidence": 1.0, "reason": "материал выбран пользователем",
        }]
    await call.answer("Принято")
    await show_result(call.message, call.from_user.id)


@dp.callback_query(F.data == "done")
async def on_done(call: CallbackQuery) -> None:
    st = user_state(call.from_user.id)
    ids = recyclable_ids(st["items"])
    if not ids:
        await call.answer("Уже записано 👍")
        return
    stats.add(call.from_user.id, ids)
    st["items"] = []  # чтобы не посчитать дважды
    await call.answer("Записал!")
    await call.message.answer(f"🌱 Молодец! Записал {len(ids)} предм. в твою статистику.\n\n" + stats_text(call.from_user.id))


def stats_text(user_id: int) -> str:
    data = stats.get(user_id)
    if not data:
        return "📊 Ты ещё ничего не сдавал(а). Пришли фото упаковки, чтобы начать!"
    total = sum(data.values())
    lines = [f"📊 <b>Твоя статистика</b>: сдано предметов — {total}\n"]
    for mid, n in sorted(data.items(), key=lambda x: -x[1]):
        if mid in MATERIALS:
            lines.append(f"• {escape(short_name(mid))}: {n}")
    return "\n".join(lines)


@dp.message(F.location)
async def on_location(message: Message) -> None:
    st = user_state(message.from_user.id)
    st["location"] = (message.location.latitude, message.location.longitude)
    if st["items"]:
        await send_points(message, message.from_user.id)
    else:
        await message.answer("📍 Геолокацию запомнил. Теперь пришли фото упаковки.")


@dp.message(F.text == BTN_STATS)
async def on_stats(message: Message) -> None:
    await message.answer(stats_text(message.from_user.id))


@dp.message(F.text == BTN_HELP)
async def on_help(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=MAIN_KB)


@dp.message(F.text)
async def on_question(message: Message, bot: Bot) -> None:
    """Вопрос текстом: ИИ отвечает по базе знаний."""
    await bot.send_chat_action(message.chat.id, "typing")
    st = user_state(message.from_user.id)
    try:
        text = await ai.answer(message.text, build_context(st))
        st["history"] = (st["history"] + [(message.text[:300], text[:500])])[-3:]
    except Exception:
        logging.exception("Ошибка ответа на вопрос")
        text = "😔 ИИ сейчас не отвечает. Попробуй ещё раз через минуту."
    await message.answer(escape(text))


async def main() -> None:
    token = os.getenv("BOT_TOKEN")
    if not token or not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("Не найдены BOT_TOKEN или GEMINI_API_KEY. Заполни файл .env (см. README.md).")
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    logging.info("Бот запущен. Остановить: Ctrl+C")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
