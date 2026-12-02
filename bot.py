import asyncio
import logging
import os
import re
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from openai import AsyncOpenAI

# ===== НАСТРОЙКИ =====
BOT_TOKEN = os.environ.get("BOT_TOKEN")
ZVENO_API_KEY = os.environ.get("ZVENO_API_KEY")

client = AsyncOpenAI(
    api_key=ZVENO_API_KEY,
    base_url="https://api.zveno.ai/v1"
)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
user_posts = {}

def get_mode_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Просто структура + ссылка", callback_data="simple")],
        [InlineKeyboardButton(text="🧠 AI пересказ (без ссылки)", callback_data="ai")]
    ])

@dp.message(Command("start"))
async def start_cmd(message: types.Message):
    await message.answer(
        "Привет! Перешли мне пост из канала (или отправь текст), и я переделаю его.",
        reply_markup=get_mode_keyboard()
    )

@dp.message(F.text | F.photo)
async def handle_post(message: types.Message):
    text = message.text or message.caption or ""
    if not text.strip():
        await message.answer("Не вижу текста. Перешли пост или напиши текст.")
        return
    post_link = ""
    if message.forward_from_chat and message.forward_from_message_id:
        chat_username = message.forward_from_chat.username
        if chat_username:
            post_link = f"https://t.me/{chat_username}/{message.forward_from_message_id}"
        else:
            chat_id_str = str(message.forward_from_chat.id).replace("-100", "")
            post_link = f"https://t.me/c/{chat_id_str}/{message.forward_from_message_id}"
    
    photo_id = message.photo[-1].file_id if message.photo else None
    user_posts[message.message_id] = {"text": text, "link": post_link, "photo": photo_id}
    
    await message.answer(
        "Выбери режим обработки:", 
        reply_markup=get_mode_keyboard(), 
        reply_to_message_id=message.message_id
    )

@dp.callback_query(F.data.in_({"simple", "ai"}))
async def process_mode(callback: CallbackQuery):
    original_msg_id = callback.message.reply_to_message.message_id if callback.message.reply_to_message else None
    post_data = user_posts.get(original_msg_id)
    if not post_data:
        await callback.answer("Ошибка: пост не найден. Перешли его заново.", show_alert=True)
        return
    await callback.answer("Обрабатываю...")
    await callback.message.edit_reply_markup(reply_markup=None)
    
    original_text = post_data["text"]
    post_link = post_data["link"]
    photo_id = post_data.get("photo")
    mode = callback.data

    # Жесткая инструкция для нейросети, чтобы она соблюдала формат
    if mode == "simple":
        prompt = (
            "Ты — профессиональный редактор Telegram-канала. Разбей текст на логические абзацы. "
            "ИСПРАВЬ все грамматические и орфографические ошибки. Сделай текст кратким, оставь только суть. "
            "СТРОГО отвечай на русском языке. НЕ ИСПОЛЬЗУЙ символы Markdown (звездочки, решетки). "
            "Твой ответ должен быть СТРОГО в таком формате:\n"
            "===TITLE===\n(Придумай краткий заголовок)\n"
            "===BODY===\n(Основной текст. КАЖДЫЙ абзац начинай с дефиса и пробела '- ')\n"
            "===PS===\n(Короткий вывод, начинающийся с 'P.S. ')\n\n"
            f"Текст: {original_text}"
        )
    else:
        prompt = (
            "Ты — креативный редактор Telegram-канала. Полностью перепиши этот текст своими словами. "
            "Убери всю 'воду', оставь только факты и суть. Сделай текст коротким и живым. "
            "ИСПРАВЬ все грамматические ошибки. СТРОГО отвечай на русском языке. НЕ ИСПОЛЬЗУЙ символы Markdown (звездочки, решетки). "
            "Твой ответ должен быть СТРОГО в таком формате:\n"
            "===TITLE===\n(Придумай краткий заголовок)\n"
            "===BODY===\n(Основной текст. КАЖДЫЙ абзац начинай с дефиса и пробела '- ')\n"
            "===PS===\n(Короткий вывод, начинающийся с 'P.S. ')\n\n"
            f"Текст: {original_text}"
        )

    try:
        response = await client.chat.completions.create(
            model="nvidia/nemotron-3-ultra-550b-a55b:free",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.5,
        )
        result = response.choices[0].message.content
    except Exception as e:
        await callback.message.answer(f"Ошибка нейросети:\n{e}")
        return

    # Убираем все случайные звездочки на всякий случай
    result = result.replace("**", "").replace("*", "")

    # Разбираем ответ нейросети по маркерам
    title = ""
    body = result
    ps = ""

    title_match = re.search(r"===TITLE===(.*?)===BODY===", result, re.DOTALL)
    body_match = re.search(r"===BODY===(.*?)===PS===", result, re.DOTALL)
    ps_match = re.search(r"===PS===(.*)", result, re.DOTALL)

    if title_match and body_match:
        title = title_match.group(1).strip()
        body = body_match.group(1).strip()
        ps = ps_match.group(1).strip() if ps_match else ""
    else:
        # Если нейросеть затупила и не соблюла формат, просто берем весь текст
        body = result

    # На всякий случай проверяем, чтобы каждый абзац начинался с "- "
    formatted_body_lines = []
    for line in body.split('\n'):
        line = line.strip()
        if line:
            if not line.startswith('- '):
                line = f"- {line}"
            formatted_body_lines.append(line)
    body = '\n'.join(formatted_body_lines)

    # Собираем финальный текст
    final_text = ""
    if title:
        final_text += f"<b>{title}</b>\n\n"
    
    final_text += f"<blockquote>{body}</blockquote>"
    
    if ps:
        final_text += f"\n\n{ps}"
        
    if mode == "simple" and post_link:
        final_text += f'\n\n<a href="{post_link}">🔗 Ссылка на пост</a>'

    # Отправка
    if photo_id:
        if len(final_text) <= 1024:
            # Если текст влезает в лимит подписи к фото
            try:
                await callback.message.answer_photo(
                    photo=photo_id,
                    caption=final_text,
                    parse_mode="HTML",
                    reply_to_message_id=callback.message.reply_to_message.message_id
                )
            except Exception:
                await callback.message.answer(final_text, parse_mode="HTML")
        else:
            # Если текст слишком длинный для подписи, отправляем фото, а потом текст
            await callback.message.answer_photo(
                photo=photo_id,
                reply_to_message_id=callback.message.reply_to_message.message_id
            )
            await callback.message.answer(final_text, parse_mode="HTML")
    else:
        await callback.message.answer(
            final_text, 
            parse_mode="HTML",
            reply_to_message_id=callback.message.reply_to_message.message_id
        )

# ===== ВЕБ-СЕРВЕР ДЛЯ RENDER =====
async def healthcheck(request):
    return web.Response(text="Bot is running!")

async def webhook_handler(request):
    update = types.Update.model_validate(await request.json(), context={"bot": bot})
    await dp.feed_update(bot, update)
    return web.Response()

async def on_startup(app):
    try:
        webhook_url = f"{os.environ.get('RENDER_EXTERNAL_URL')}/webhook"
        await bot.set_webhook(webhook_url)
        logging.info(f"Webhook set to {webhook_url}")
    except Exception as e:
        logging.error(f"Failed to set webhook: {e}")

def create_app():
    app = web.Application()
    app.router.add_get("/", healthcheck)
    app.router.add_post("/webhook", webhook_handler)
    app.on_startup.append(on_startup)
    return app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app = create_app()
    port = int(os.environ.get("PORT", 8080))
    web.run_app(app, host="0.0.0.0", port=port)
