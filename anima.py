import asyncio
import csv
import io
import json
import logging
import os
from collections import Counter
from uuid import uuid4

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

# --- SETUP AND CONFIGURATION ---
load_dotenv(f"fileid.env")  # Load variables from .env file

API_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))
GREETING_PHOTO_FILE_ID = os.getenv("GREETING_PHOTO_FILE_ID")

if not API_TOKEN:
    raise ValueError("No BOT_TOKEN found in environment variables. Please create a .env file.")

# --- CONSTANTS & DATA FILES ---
VOTE_FILE = "votes.json" # For the initial poll
SUGGESTION_FILE = "suggestions.json" # For APPROVED anime
PENDING_SUGGESTIONS_FILE = "pending_suggestions.json" # For suggestions awaiting admin approval
VOTER_FILE = "voter_tracking.json" # To track who voted for what

CHANNEL_DISPLAY_NAMES = ['Yume TV', 'Yume Fan Club']
CHANNELS_TO_CHECK = ['@yume_netTv', '@yume_fanclub']

# --- PREDEFINED ANIME LIST ---
# Add any anime you want to always be in the vote here.
PREDEFINED_ANIME_LIST = [
    "Наруто",
    "Блич",
    "One Piece",
    "Атак на титанов",
    "Могическая битва",
    "Клинок Демонов",
    "Моя геройская академия",
    "Ковбой Бибоп",
    "Тетрадь смерти",
    "Стальной алхимик",
    "Ванпанчмен",
    "Токийский гуль",
    "Хантер x Хантер",
    "Моб Психо 100",
    "Ведьмина служба доставки",
    "Волейбол!!",
    "Дороро",
    "Семь смертных грехов",
    "Паразит",
    "Обещанный Неверленд"
]


# --- LOCALIZATION DICTIONARY ---
texts = {
    'already_voted': {
        'ru': "❗️ Вы уже проголосовали. Спасибо!\n\n"
              f"🔔 Следите за новостями на наших каналах!",
        'uz': "❗️ Siz allaqachon ovoz bergansiz. Rahmat!\n\n"
              f"🔔 Yangiliklarni bizning kanallarimizda kuzatib boring!"
    },
    'ask_generation': {
        'ru': "📺 Какие аниме вы предпочитаете?",
        'uz': "📺 Qaysi turdagi animlarni afzal ko'rasiz?"
    },
    'ask_type': {
        'ru': "🆚 Что в первую очередь показать на телеканале?",
        'uz': "🆚 Telekanalda birinchi navbatda nimani ko'rsatish kerak?"
    },
    'gen_old': {'ru': "Старое поколение (Наруто, Блич)", 'uz': "Eski avlod (Naruto, Bleach)"},
    'gen_new': {'ru': "Новое поколение (Клинок Демонов)", 'uz': "Yangi avlod (Demon Slayer)"},
    'gen_modern': {'ru': "Современное поколение (Магическая Битва)", 'uz': "Zamonaviy avlod (Jujutsu Kaisen)"},
    'type_new': {'ru': "Новые релизы", 'uz': "Yangi relizlar"},
    'type_finished': {'ru': "Завершенные", 'uz': "Tugallangan"},
    'type_all': {'ru': "Оба варианта", 'uz': "Ikkalasi ham"},
    'show_results_button': {
        'ru': "📊 Показать результаты",
        'uz': "📊 Natijalarni ko'rish"
    }
}

# --- INITIALIZATION ---
bot = Bot(token=API_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
logging.basicConfig(level=logging.INFO)


# --- FSM STATES ---
class UserFlow(StatesGroup):
    choosing_language = State()
    voting_voice = State()
    voting_generation = State()
    voting_type = State()

class AdminStates(StatesGroup):
    waiting_for_broadcast = State()

class SuggestionFlow(StatesGroup):
    waiting_for_suggestion = State()


# --- CALLBACK DATA FACTORIES ---
class LanguageCallback(CallbackData, prefix="lang"):
    code: str

class VoiceCallback(CallbackData, prefix="voice"):
    name: str

class GenerationCallback(CallbackData, prefix="gen"):
    name: str

class TypeCallback(CallbackData, prefix="type"):
    name: str

class ActionCallback(CallbackData, prefix="action"):
    name: str

class ApprovalCallback(CallbackData, prefix="approval"):
    action: str # 'approve' or 'decline'
    suggestion_id: str

class VoteAnimeCallback(CallbackData, prefix="vote_anime"):
    anime_title: str


# --- HELPER FUNCTIONS ---
def load_data(filename: str) -> dict:
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_data(data: dict, filename: str):
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

async def broadcast_message(message: types.Message):
    """Helper function to broadcast a message to all users, now with keyboard support."""
    users = load_data(VOTE_FILE).keys()
    if not users:
        await bot.send_message(ADMIN_ID, "Нет пользователей для рассылки.")
        return 0, 0

    success_count = 0
    fail_count = 0
    for user_id in users:
        if int(user_id) == ADMIN_ID:
            continue
        try:
            if message.reply_markup:
                await bot.send_message(
                    chat_id=user_id,
                    text=message.text,
                    reply_markup=message.reply_markup
                )
            else:
                 await bot.copy_message(chat_id=user_id, from_chat_id=message.chat.id, message_id=message.message_id)

            success_count += 1
            await asyncio.sleep(0.1)
        except Exception as e:
            fail_count += 1
            logging.error(f"Failed to send message to {user_id}: {e}")
    return success_count, fail_count

# --- ORIGINAL BOT LOGIC (UNCHANGED) ---

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_id = str(message.from_user.id)
    all_votes = load_data(VOTE_FILE)
    if user_id not in all_votes:
        all_votes[user_id] = {"full_name": message.from_user.full_name, "username": message.from_user.username}
        save_data(all_votes, VOTE_FILE)

    if all_votes[user_id].get("type"):
        lang = all_votes[user_id].get('language', 'ru')
        await message.answer(texts['already_voted'][lang])
        return

    await show_greeting(message)

async def send_vote_to_admin(user: types.User, vote_data: dict):
    user_link = f"<a href='tg://user?id={user.id}'>{user.full_name}</a>"
    username = f"(@{user.username})" if user.username else ""
    text = (f"📊 <b>New Vote!</b>\n\n"
            f"<b>From:</b> {user_link} {username}\n"
            f"<b>User ID:</b> <code>{user.id}</code>\n\n"
            f"🌐 <b>Language:</b> {vote_data.get('language')}\n"
            f"🎙 <b>Voiceover:</b> {vote_data.get('voiceover')}\n"
            f"🎨 <b>Generation:</b> {vote_data.get('generation')}\n"
            f"📺 <b>Type:</b> {vote_data.get('type')}")
    try:
        await bot.send_message(chat_id=ADMIN_ID, text=text)
    except Exception as e:
        logging.error(f"Failed to send message to admin {ADMIN_ID}: {e}")

async def show_greeting(message: types.Message):
    text = ("✨ Русский:\n"
            "<b>Добро пожаловать в YUME TV! 🎉</b>\n"
            "Теперь выбор за вами — какое аниме показать в эфире следующим?\n\n"
            "✨ O'zbekcha:\n"
            "<b>YUME TV ga xush kelibsiz! 🎉</b>\n"
            "Endi navbat sizda — keyingi efirda qaysi animeni ko‘rishni xohlaysiz?")
    keyboard = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(
            text="🚀 Начать / Boshlash",
            callback_data=ActionCallback(name="start_voting").pack()
        )]
    ])
    try:
        if not GREETING_PHOTO_FILE_ID or GREETING_PHOTO_FILE_ID == "ЗАМЕНИТЕ_ЭТО_НА_ВАШ_FILE_ID_ФОТО":
            raise ValueError("Greeting photo file_id is not set in .env file")
        await message.answer_photo(photo=GREETING_PHOTO_FILE_ID, caption=text, reply_markup=keyboard)
    except Exception as e:
        logging.error(f"Could not send photo (is file_id correct?): {e}. Sending text instead.")
        await message.answer(text, reply_markup=keyboard)

def generate_results_text() -> str:
    data = load_data(VOTE_FILE)
    if not data:
        return "❌ Голосов пока нет."
    total_votes = len(data)
    voice_counter = Counter(d.get('voiceover') for d in data.values())
    gen_counter = Counter(d.get('generation') for d in data.values())
    type_counter = Counter(d.get('type') for d in data.values())
    lang_counter = Counter(d.get('language') for d in data.values())
    text = f"📊 <b>Всего голосов: {total_votes}</b>\n\n"
    text += "<b>🌐 Языки:</b>\n"
    for lang, count in lang_counter.items():
        text += f"• {lang or 'N/A'}: {count}\n"
    text += "\n<b>🎙 Озвучки:</b>\n"
    for voice, count in voice_counter.items():
        text += f"• {voice or 'N/A'}: {count}\n"
    text += "\n<b>🎨 Поколения:</b>\n"
    for gen, count in gen_counter.items():
        text += f"• {gen or 'N/A'}: {count}\n"
    text += "\n<b>📺 Типы серий:</b>\n"
    for t, count in type_counter.items():
        text += f"• {t or 'N/A'}: {count}\n"
    return text

@dp.message(Command("changevote"))
async def cmd_change_vote(message: types.Message):
    user_id = str(message.from_user.id)
    data = load_data(VOTE_FILE)
    user_vote = data.get(user_id)
    if not user_vote:
        await message.answer("Вы еще не голосовали. Используйте /start, чтобы начать.")
        return
    lang = user_vote.get('language', 'ru')
    text_lang = {'ru': "Ваш текущий голос:", 'uz': "Sizning joriy ovozingiz:"}
    reset_btn_lang = {'ru': "🔄 Проголосовать заново", 'uz': "🔄 Qayta ovoz berish"}
    vote_details = (
        f"<b>{text_lang[lang]}</b>\n\n"
        f"<b>Язык:</b> {user_vote.get('language', 'N/A')}\n"
        f"<b>Озвучка:</b> {user_vote.get('voiceover', 'N/A')}\n"
        f"<b>Поколение:</b> {user_vote.get('generation', 'N/A')}\n"
        f"<b>Тип:</b> {user_vote.get('type', 'N/A')}"
    )
    keyboard = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(
            text=reset_btn_lang[lang],
            callback_data=ActionCallback(name="reset_vote").pack()
        )]
    ])
    await message.answer(vote_details, reply_markup=keyboard)

@dp.callback_query(ActionCallback.filter(F.name == "start_voting"))
async def handle_start_voting(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.delete()
    await start_language_choice(callback.message, state)

@dp.callback_query(ActionCallback.filter(F.name == "reset_vote"))
async def handle_reset_vote(callback: types.CallbackQuery):
    user_id = str(callback.from_user.id)
    data = load_data(VOTE_FILE)
    if user_id in data:
        data[user_id].pop('language', None)
        data[user_id].pop('voiceover', None)
        data[user_id].pop('generation', None)
        data[user_id].pop('type', None)
        save_data(data, VOTE_FILE)
    await callback.message.delete()
    await callback.answer("Ваш голос сброшен! Начинаем заново.", show_alert=True)
    await show_greeting(callback.message)

@dp.callback_query(ActionCallback.filter(F.name == "show_results"))
async def show_public_results(callback: types.CallbackQuery):
    await callback.answer()
    results_text = generate_results_text()
    await callback.message.answer(results_text)

async def start_language_choice(message: types.Message, state: FSMContext):
    await state.set_state(UserFlow.choosing_language)
    keyboard = [
        [types.InlineKeyboardButton(text="🇷🇺 Русский", callback_data=LanguageCallback(code="ru").pack())],
        [types.InlineKeyboardButton(text="🇺🇿 O'zbekcha", callback_data=LanguageCallback(code="uz").pack())]
    ]
    await message.answer("Пожалуйста, выберите язык / Tilni tanlang:", reply_markup=types.InlineKeyboardMarkup(inline_keyboard=keyboard))

@dp.callback_query(UserFlow.choosing_language, LanguageCallback.filter())
async def handle_language_choice(callback: types.CallbackQuery, callback_data: LanguageCallback, state: FSMContext):
    await state.update_data(language=callback_data.code)
    await state.set_state(UserFlow.voting_voice)
    text = ""
    keyboard_buttons = []
    if callback_data.code == 'ru':
        text = "🎙 Какую озвучку вы предпочитаете?"
        voices = ["Anilibria", "AniDub", "AnimeVost"]
        keyboard_buttons = [[types.InlineKeyboardButton(text=v, callback_data=VoiceCallback(name=v).pack())] for v in voices]
    elif callback_data.code == 'uz':
        text = "🎙 Qaysi ovozlashtirishni afzal ko'rasiz?"
        voices = ["UzMovi", "AmeDia"]
        keyboard_buttons = [[types.InlineKeyboardButton(text=v, callback_data=VoiceCallback(name=v).pack())] for v in voices]
    await callback.message.edit_text(text, reply_markup=types.InlineKeyboardMarkup(inline_keyboard=keyboard_buttons))

@dp.callback_query(UserFlow.voting_voice, VoiceCallback.filter())
async def handle_voice_vote(callback: types.CallbackQuery, callback_data: VoiceCallback, state: FSMContext):
    await state.update_data(voiceover=callback_data.name)
    await state.set_state(UserFlow.voting_generation)
    data = await state.get_data()
    lang = data.get('language', 'ru')
    keyboard = [[types.InlineKeyboardButton(text=texts[f'gen_{g}'][lang], callback_data=GenerationCallback(name=g).pack())] for g in ["old", "new", "modern"]]
    await callback.message.edit_text(texts['ask_generation'][lang], reply_markup=types.InlineKeyboardMarkup(inline_keyboard=keyboard))

@dp.callback_query(UserFlow.voting_generation, GenerationCallback.filter())
async def handle_gen_vote(callback: types.CallbackQuery, callback_data: GenerationCallback, state: FSMContext):
    await state.update_data(generation=callback_data.name)
    await state.set_state(UserFlow.voting_type)
    data = await state.get_data()
    lang = data.get('language', 'ru')
    keyboard = [[types.InlineKeyboardButton(text=texts[f'type_{t}'][lang], callback_data=TypeCallback(name=t).pack())] for t in ["new", "finished", "all"]]
    await callback.message.edit_text(texts['ask_type'][lang], reply_markup=types.InlineKeyboardMarkup(inline_keyboard=keyboard))

@dp.callback_query(UserFlow.voting_type, TypeCallback.filter())
async def handle_type_vote(callback: types.CallbackQuery, callback_data: TypeCallback, state: FSMContext):
    await state.update_data(type=callback_data.name)
    user_data = await state.get_data()
    lang = user_data.get('language', 'ru')
    await state.clear()
    user_id = str(callback.from_user.id)
    all_votes = load_data(VOTE_FILE)
    all_votes[user_id].update(user_data)
    save_data(all_votes, VOTE_FILE)
    await send_vote_to_admin(user=callback.from_user, vote_data=user_data)
    final_text = ("✅ <b>Спасибо! Ваш голос учтён.</b>\n\n"
                  "Вы можете изменить свой выбор командой /changevote. Чтобы следить за результатами, нажмите кнопку ниже или подпишитесь на наши каналы:") if lang == 'ru' else \
                 ("✅ <b>Rahmat! Sizning ovozingiz qabul qilindi.</b>\n\n"
                  "Ovozingizni /changevote yordamida o'zgartirishingiz mumkin. Natijalarni ko'rish учун quyidagi tugmani bosing yoki kanallarimizga obuna bo'ling:")
    final_keyboard = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text=texts['show_results_button'][lang], callback_data=ActionCallback(name="show_results").pack())],
        [types.InlineKeyboardButton(text=f"🔔 {CHANNEL_DISPLAY_NAMES[0]}", url=f"https://t.me/{CHANNELS_TO_CHECK[0][1:]}")],
        [types.InlineKeyboardButton(text=f"🔔 {CHANNEL_DISPLAY_NAMES[1]}", url=f"https://t.me/{CHANNELS_TO_CHECK[1][1:]}")]
    ])
    await callback.message.edit_text(final_text, reply_markup=final_keyboard)

# --- ANIME SUGGESTION WITH ADMIN APPROVAL ---

@dp.message(Command("suggest"))
async def cmd_suggest(message: types.Message, state: FSMContext):
    await state.set_state(SuggestionFlow.waiting_for_suggestion)
    await message.answer(
        "📝 Введите название аниме, которое вы хотите предложить для просмотра.\n\n"
        "<b>Правила:</b> без хентая. Ваше предложение будет отправлено на проверку."
    )

@dp.message(SuggestionFlow.waiting_for_suggestion, F.text, ~F.text.startswith('/'))
async def process_suggestion(message: types.Message, state: FSMContext):
    suggestion_text = message.text.strip()
    if 'hentai' in suggestion_text.lower():
        await message.answer("❌ Запрещенный контент. Пожалуйста, предложите другое аниме.")
        return

    # Check against pending and approved suggestions to prevent duplicates
    pending_suggestions = load_data(PENDING_SUGGESTIONS_FILE)
    approved_suggestions = load_data(SUGGESTION_FILE)
    
    is_duplicate = any(
        s['title'].lower() == suggestion_text.lower() for s in pending_suggestions.values()
    ) or any(
        title.lower() == suggestion_text.lower() for title in approved_suggestions.keys()
    )

    if is_duplicate:
        await message.answer("❗️ Такое аниме уже было предложено или ожидает проверки.")
        await state.clear()
        return

    suggestion_id = str(uuid4()) # Generate a unique ID for this suggestion
    pending_suggestions[suggestion_id] = {
        "title": suggestion_text,
        "suggester_id": message.from_user.id,
        "suggester_name": message.from_user.full_name
    }
    save_data(pending_suggestions, PENDING_SUGGESTIONS_FILE)

    # Notify admin
    admin_text = (
        f"🆕 <b>Новое предложение аниме!</b>\n\n"
        f"<b>От:</b> {message.from_user.full_name} (ID: <code>{message.from_user.id}</code>)\n"
        f"<b>Название:</b> {suggestion_text}"
    )
    keyboard = types.InlineKeyboardMarkup(inline_keyboard=[[
        types.InlineKeyboardButton(text="✅ Одобрить", callback_data=ApprovalCallback(action="approve", suggestion_id=suggestion_id).pack()),
        types.InlineKeyboardButton(text="❌ Отклонить", callback_data=ApprovalCallback(action="decline", suggestion_id=suggestion_id).pack())
    ]])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=keyboard)

    await message.answer("✅ Спасибо! Ваше предложение отправлено на проверку администратору.")
    await state.clear()

@dp.callback_query(ApprovalCallback.filter())
async def handle_suggestion_approval(callback: types.CallbackQuery, callback_data: ApprovalCallback):
    pending_suggestions = load_data(PENDING_SUGGESTIONS_FILE)
    suggestion_id = callback_data.suggestion_id
    
    if suggestion_id not in pending_suggestions:
        await callback.message.edit_text("<i>Это предложение уже было обработано.</i>")
        await callback.answer()
        return

    suggestion_data = pending_suggestions.pop(suggestion_id) # Remove from pending
    save_data(pending_suggestions, PENDING_SUGGESTIONS_FILE)

    if callback_data.action == "approve":
        approved_suggestions = load_data(SUGGESTION_FILE)
        approved_suggestions[suggestion_data['title']] = {
            "suggester_id": suggestion_data['suggester_id'],
            "suggester_name": suggestion_data['suggester_name'],
            "votes": 0
        }
        save_data(approved_suggestions, SUGGESTION_FILE)
        await callback.message.edit_text(f"✅ Предложение «{suggestion_data['title']}» <b>одобрено</b>.")
    else: # Decline
        await callback.message.edit_text(f"❌ Предложение «{suggestion_data['title']}» <b>отклонено</b>.")
    
    await callback.answer()


# --- VOTING PROCESS ---

def build_vote_keyboard(vote_options: dict) -> types.InlineKeyboardMarkup:
    """Builds a two-column keyboard for the voting poll."""
    builder = InlineKeyboardBuilder()
    sorted_options = sorted(vote_options.items(), key=lambda item: item[1].get('votes', 0), reverse=True)
    
    for title, _ in sorted_options:
        builder.button(
            text=title,  # FIX: Use only the title for shorter button text
            callback_data=VoteAnimeCallback(anime_title=title).pack()
        )
    # Arrange buttons in 2 columns
    builder.adjust(2)
    return builder.as_markup()

@dp.message(Command("startvote"), F.from_user.id == ADMIN_ID)
async def cmd_start_voting(message: types.Message):
    approved_suggestions = load_data(SUGGESTION_FILE)
    
    # Combine approved suggestions with the predefined list
    final_vote_options = {**approved_suggestions}
    for anime in PREDEFINED_ANIME_LIST:
        if anime not in final_vote_options:
            final_vote_options[anime] = {"suggester_name": "Yume TV", "votes": 0}

    if not final_vote_options:
        await message.answer("😔 Нет одобренных или предопределенных предложений для начала голосования.")
        return
    
    # Reset old votes and save the final list for voting
    save_data({}, VOTER_FILE)
    for title in final_vote_options:
        final_vote_options[title]['votes'] = 0
    save_data(final_vote_options, SUGGESTION_FILE)

    text = "🗳️ <b>ГОЛОСОВАНИЕ ОТКРЫТО!</b> 🗳️\n\nВыберите аниме для следующего стрима:"
    for title, data in final_vote_options.items():
        text += f"\n• <b>{title}</b> - Голосов: {data.get('votes', 0)}"
    
    keyboard = build_vote_keyboard(final_vote_options)
    
    voting_message = await message.answer(text, reply_markup=keyboard)
    
    await message.answer("✅ Рассылаю приглашение к голосованию всем пользователям...")
    await broadcast_message(voting_message)

@dp.callback_query(VoteAnimeCallback.filter())
async def process_anime_vote(callback: types.CallbackQuery, callback_data: VoteAnimeCallback):
    user_id = str(callback.from_user.id)
    suggestions = load_data(SUGGESTION_FILE)
    voters = load_data(VOTER_FILE)
    new_vote = callback_data.anime_title

    if user_id in voters and voters.get(user_id) == new_vote:
        await callback.answer(f"❗️ Вы уже голосовали за «{new_vote}».", show_alert=True)
        return

    if user_id in voters:
        old_vote = voters[user_id]
        if old_vote in suggestions:
            suggestions[old_vote]['votes'] = max(0, suggestions[old_vote]['votes'] - 1)

    if new_vote in suggestions:
        suggestions[new_vote]['votes'] += 1
    
    voters[user_id] = new_vote
    
    save_data(suggestions, SUGGESTION_FILE)
    save_data(voters, VOTER_FILE)
    await callback.answer(f"✅ Ваш голос за «{new_vote}» учтён!", show_alert=True)
    
    text = "🗳️ <b>ГОЛОСОВАНИЕ ОТКРЫТО!</b> 🗳️\n\nВыберите аниме для следующего стрима:"
    sorted_suggestions = sorted(suggestions.items(), key=lambda item: item[1]['votes'], reverse=True)
    for title, data in sorted_suggestions:
        text += f"\n• <b>{title}</b> - Голосов: {data['votes']}"
    
    keyboard = build_vote_keyboard(suggestions)
    
    try:
        await callback.message.edit_text(text, reply_markup=keyboard)
    except Exception as e:
        logging.warning(f"Could not edit vote message: {e}")


# --- ADMIN HANDLERS ---
@dp.message(Command("admin"), F.from_user.id == ADMIN_ID)
async def cmd_admin_panel(message: types.Message):
    data = load_data(VOTE_FILE)
    total_users = len(data)
    text = (f"<b>👑 Admin Panel</b>\n\n"
            f"👥 Total users: <b>{total_users}</b>\n\n"
            f"<b>--- Основные команды ---</b>\n"
            "/broadcast - Рассылка сообщения\n"
            "/export - Экспорт голосов (опросник)\n"
            "/results - Статистика (опросник)\n\n"
            f"<b>--- Голосование за аниме ---</b>\n"
            "/startnewround - Начать прием предложений\n"
            "/startvote - Начать голосование\n"
            "/endround - Завершить раунд и объявить победителя")
    await message.answer(text)

@dp.message(Command("startnewround"), F.from_user.id == ADMIN_ID)
async def cmd_start_new_round(message: types.Message):
    save_data({}, SUGGESTION_FILE)
    save_data({}, PENDING_SUGGESTIONS_FILE)
    save_data({}, VOTER_FILE)
    await message.answer("✅ Новый раунд запущен! Все одобренные, ожидающие и отданные голоса были сброшены.")
    broadcast_text = ("🎉 <b>Начинается новый раунд предложений аниме для стрима!</b>\n\n"
                      "Предложите свой вариант командой /suggest")
    broadcast_msg = await bot.send_message(chat_id=ADMIN_ID, text=broadcast_text)
    await broadcast_message(broadcast_msg)

@dp.message(Command("endround"), F.from_user.id == ADMIN_ID)
async def cmd_end_round(message: types.Message):
    suggestions = load_data(SUGGESTION_FILE)
    if not suggestions:
        await message.answer("❌ Нечего завершать, нет одобренных предложений.")
        return

    max_votes = -1
    winners = []
    for title, data in suggestions.items():
        if data['votes'] > max_votes:
            max_votes = data['votes']
            winners = [title]
        elif data['votes'] == max_votes:
            winners.append(title)
    
    if len(winners) > 1:
        winner_text = "ничья между: <b>" + "</b> и <b>".join(winners) + "</b>"
    else:
        winner_text = f"<b>✨ {winners[0]} ✨</b>"

    result_text = (f"🏆 <b>Голосование завершено!</b> 🏆\n\n"
                   f"Победителем становится...\n"
                   f"{winner_text}\n"
                   f"С результатом в <b>{max_votes}</b> голосов!\n\n"
                   f"Следите за анонсами на канале, скоро увидимся на стриме!")
    result_msg = await bot.send_message(chat_id=ADMIN_ID, text=result_text)
    await broadcast_message(result_msg)
    await message.answer(f"✅ Раунд завершен. Победитель: {winner_text}. Результаты разосланы.")

@dp.message(Command("broadcast"), F.from_user.id == ADMIN_ID)
async def cmd_broadcast(message: types.Message, state: FSMContext):
    keyboard = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text="❌ Отмена", callback_data=ActionCallback(name="cancel_broadcast").pack())]
    ])
    await message.answer("Пришлите сообщение для рассылки.", reply_markup=keyboard)
    await state.set_state(AdminStates.waiting_for_broadcast)

@dp.callback_query(AdminStates.waiting_for_broadcast, ActionCallback.filter(F.name == "cancel_broadcast"))
async def cancel_broadcast(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Рассылка отменена.")

@dp.message(AdminStates.waiting_for_broadcast, F.from_user.id == ADMIN_ID)
async def process_broadcast(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Начинаю рассылку...")
    success, fail = await broadcast_message(message)
    await message.answer(f"✅ Рассылка завершена!\n"
                         f"Успешно: {success}\n"
                         f"Не удалось: {fail}")


@dp.message(Command("export"), F.from_user.id == ADMIN_ID)
async def cmd_export(message: types.Message):
    data = load_data(VOTE_FILE)
    if not any(d.get('type') for d in data.values()):
        await message.answer("❌ Нет голосов в опроснике для экспорта.")
        return
    output = io.StringIO()
    writer = csv.writer(output)
    headers = ["user_id", "full_name", "username", "language", "voiceover", "generation", "type"]
    writer.writerow(headers)
    for user_id, vote in data.items():
        if not vote.get('type'): continue
        writer.writerow([
            user_id, vote.get('full_name'), vote.get('username'), vote.get('language'),
            vote.get('voiceover'), vote.get('generation'), vote.get('type')
        ])
    output.seek(0)
    file = types.BufferedInputFile(output.getvalue().encode('utf-8-sig'), filename="poll_votes.csv")
    await message.answer_document(file, caption="✅ Экспорт голосов из основного опросника.")

@dp.message(Command("results"), F.from_user.id == ADMIN_ID)
async def cmd_results(message: types.Message):
    results_text = generate_results_text()
    await message.answer(results_text)

# --- MAIN EXECUTION ---
async def main():
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

