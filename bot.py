import asyncio
import logging
import os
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
    user_posts[message.message_id] = {"text": text, "link": post_link}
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
    mode = callback.data

    if mode == "simple":
        # ИСПРАВЛЕННЫЙ ПРОМПТ: Требуем грамматику, только суть и строго русский язык
        prompt = (
            "Ты — профессиональный редактор Telegram-канала. Разбей текст на логические абзацы. "
            "ИСПРАВЬ все грамматические и орфографические ошибки. Сделай текст максимально кратким, оставь только суть. "
            "СТРОГО отвечай на русском языке. В конце добавь абзац с заголовком '📌 Итог:' и в 1 предложении напиши главную мысль. "
            f"Текст: {original_text}"
        )
    else:
        # ИСПРАВЛЕННЫЙ ПРОМПТ: Требуем убрать воду, только суть и строго русский
        prompt = (
            "Ты — креативный редактор Telegram-канала. Полностью перепиши этот текст своими словами. "
            "Убери всю 'воду' и лишние детали, оставь только факты и суть. Сделай текст коротким и живым. "
            "Разбей на абзацы. ИСПРАВЬ все грамматические ошибки. СТРОГО отвечай на русском языке. "
            "В конце добавь свой вывод с заголовком '💡 Итог:' на основе смысла текста. "
            f"Текст: {original_text}"
        )

    try:
        # СМЕНИЛИ МОДЕЛЬ на более умную (Ultra вместо Lightning)
        response = await client.chat.completions.create(
            model="nvidia/nemotron-3-ultra-550b-a55b:free",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.5, # Уменьшили температуру, чтобы модель меньше фантазировала
        )
        result = response.choices[0].message.content
    except Exception as e:
        await callback.message.answer(f"Ошибка нейросети:\n{e}")
        return

    if mode == "simple" and post_link:
        result += f'\n\n<a href="{post_link}">🔗 Ссылка на пост</a>'

    await callback.message.answer(
        result, 
        parse_mode="HTML", 
        reply_to_message_id=callback.message.reply_to_message.message_id
    )

# ===== ВЕБ-СЕРВЕР ДЛЯ RENDER =====
async def healthcheck(request):
    return web.Response(text="Bot is running!")

async def on_startup(app):
    webhook_url = f"{os.environ.get('RENDER_EXTERNAL_URL')}/webhook"
    await bot.set_webhook(webhook_url)
    logging.info(f"Webhook set to {webhook_url}")

async def webhook_handler(request):
    update = types.Update.model_validate(await request.json(), context={"bot": bot})
    await dp.feed_update(bot, update)
    return web.Response()

async def main():
    logging.basicConfig(level=logging.INFO)
    app = web.Application()
    app.router.add_get("/", healthcheck)
    app.router.add_post("/webhook", webhook_handler)
    
    await on_startup(app)
    
    port = int(os.environ.get("PORT", 8080))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info(f"Web server started on port {port}")
    
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
