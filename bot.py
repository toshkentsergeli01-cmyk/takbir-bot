import html
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()
SUPER_ADMIN_ID = int(os.getenv("SUPER_ADMIN_ID", "0"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

if not BOT_TOKEN or not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
    raise RuntimeError("BOT_TOKEN, SUPABASE_URL va SUPABASE_SERVICE_KEY ni .env faylga kiriting!")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
TASHKENT_TZ = timezone(timedelta(hours=5))

PRAYER_LABELS = {
    "bomdod": "Bomdod",
    "peshin": "Peshin",
    "asr": "Asr",
    "shom": "Shom",
    "xufton": "Xufton",
    "juma": "Juma",
}

router = Router()


class UpdateTimeState(StatesGroup):
    waiting_single_time = State()
    waiting_all_times = State()
    waiting_renovation_note = State()


def is_valid_hhmm(text: str) -> bool:
    return bool(re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", text.strip()))


def normalize_hhmm(text: str) -> str:
    h, m = text.strip().split(":")
    return f"{int(h):02d}:{int(m):02d}"


def get_admin_record(telegram_user_id: int):
    res = (
        supabase.table("masjid_admins")
        .select("*, mosques(*)")
        .eq("telegram_user_id", telegram_user_id)
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    return res.data[0] if res.data else None


def main_menu_kb(mosque: dict) -> InlineKeyboardMarkup:
    is_closed = mosque.get("status") == "renovation"
    status_btn_text = "🟢 Masjid ochildi (Ishlayapti)" if is_closed else "🔴 Vaqtinchalik yopiq (Remont)"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🌅 Bomdod", callback_data="edit:bomdod"),
                InlineKeyboardButton(text="☀️ Peshin", callback_data="edit:peshin"),
            ],
            [
                InlineKeyboardButton(text="🌤 Asr", callback_data="edit:asr"),
                InlineKeyboardButton(text="🌇 Shom", callback_data="edit:shom"),
            ],
            [
                InlineKeyboardButton(text="🌙 Xufton", callback_data="edit:xufton"),
                InlineKeyboardButton(text="🕌 Juma", callback_data="edit:juma"),
            ],
            [InlineKeyboardButton(text="📝 5 mahalni birdan kiritish", callback_data="edit:all")],
            [InlineKeyboardButton(text="✅ Vaqtlar oʻzgarmadi (Tasdiqlash)", callback_data="confirm:same")],
            [InlineKeyboardButton(text=status_btn_text, callback_data="toggle:status")],
        ]
    )


def format_mosque_card(mosque: dict) -> str:
    status_line = (
        f"🔴 <b>Holati:</b> Vaqtinchalik yopiq (Remont)\n"
        if mosque.get("status") == "renovation"
        else "🟢 <b>Holati:</b> Ochiq (Ishlayapti)\n"
    )
    return (
        f"🕌 <b>{mosque['name']}</b>\n"
        f"{status_line}\n"
        f"🌅 Bomdod: <code>{mosque.get('bomdod') or '—'}</code>\n"
        f"☀️ Peshin: <code>{mosque.get('peshin') or '—'}</code>\n"
        f"🌤 Asr: <code>{mosque.get('asr') or '—'}</code>\n"
        f"🌇 Shom: <code>{mosque.get('shom') or '—'}</code>\n"
        f"🌙 Xufton: <code>{mosque.get('xufton') or '—'}</code>\n"
        f"🕌 Juma: <code>{mosque.get('juma') or '12:45'}</code>\n\n"
        f"📸 <i>Masjid eshigidagi jadval rasmini yuborsangiz ham avtomatik oʻqiladi.</i>"
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id

    if uid == SUPER_ADMIN_ID:
        await message.answer(
            "Assalomu alaykum, <b>Super Admin</b>!\n\n"
            "Buyruqlar:\n"
            "• <code>/add_masul TELEGRAM_ID MASJID_SLUG ROL ISM</code> — yangi masjid masʼulini qoʻshish\n"
            "  <i>Misol:</i> <code>/add_masul 551234567 kozi-ojizlar mutavalli Abdulloh</code>\n"
            "• <code>/list_masullar</code> — barcha masʼullar roʻyxati\n"
            "• <code>/masjidlar</code> — masjid sluglarini qidirish\n\n"
            "Agar oʻzingiz ham biror masjidga biriktirilgan boʻlsangiz, pastda boshqaruv tugmalari chiqadi.",
            parse_mode="HTML",
        )

    admin = get_admin_record(uid)
    if not admin:
        if uid != SUPER_ADMIN_ID:
            await message.answer(
                "Assalomu alaykum! Ushbu bot faqat <b>Takbir</b> ilovasiga biriktirilgan "
                "masjid masʼullari (mutavalli, imom-noib, qorovul) uchun yopiq tizimdir.\n\n"
                f"Sizning Telegram ID raqamingiz: <code>{uid}</code>\n"
                "Ruxsat olish uchun ushbu raqamni <b>Takbir</b> administratsiyasiga yuboring.",
                parse_mode="HTML",
            )
        return

    mosque = admin["mosques"]
    await message.answer(
        f"Assalomu alaykum, <b>{admin['full_name']}</b> ({admin['role']})!\n\n"
        + format_mosque_card(mosque),
        reply_markup=main_menu_kb(mosque),
        parse_mode="HTML",
    )


# ==================== SUPER ADMIN COMMANDS ====================

@router.message(Command("add_masul"))
async def cmd_add_masul(message: Message):
    if message.from_user.id != SUPER_ADMIN_ID:
        return
    parts = message.text.split(maxsplit=4)
    if len(parts) < 5:
        await message.answer(
            "Format: <code>/add_masul TELEGRAM_ID MASJID_SLUG ROL ISM</code>\n"
            "Rollar: <code>imom</code>, <code>noib</code>, <code>mutavalli</code>, <code>qorovul</code>\n"
            "Misol: <code>/add_masul 551234567 novza mutavalli Dilshod</code>",
            parse_mode="HTML",
        )
        return
    try:
        tg_id = int(parts[1])
    except ValueError:
        await message.answer("TELEGRAM_ID faqat raqamlardan iborat boʻlishi kerak.")
        return

    slug, role, full_name = parts[2].strip(), parts[3].strip().lower(), parts[4].strip()
    m_res = supabase.table("mosques").select("id, name").eq("slug", slug).limit(1).execute()
    if not m_res.data:
        await message.answer(f"<code>{slug}</code> slugli masjid topilmadi. /masjidlar orqali tekshiring.", parse_mode="HTML")
        return

    mosque = m_res.data[0]
    supabase.table("masjid_admins").upsert(
        {
            "mosque_id": mosque["id"],
            "telegram_user_id": tg_id,
            "full_name": full_name,
            "role": role if role in ("imom", "noib", "mutavalli", "qorovul") else "mutavalli",
            "is_active": True,
        },
        on_conflict="telegram_user_id",
    ).execute()

    await message.answer(
        f"✅ <b>{full_name}</b> ({role}) — <b>{mosque['name']}</b> masʼuli sifatida qoʻshildi!\n"
        f"Endi u botga <code>/start</code> yozib vaqtlarni yangilashi mumkin.",
        parse_mode="HTML",
    )


@router.message(Command("list_masullar"))
async def cmd_list_masullar(message: Message):
    if message.from_user.id != SUPER_ADMIN_ID:
        return
    res = supabase.table("masjid_admins").select("full_name, role, telegram_user_id, mosques(name, slug)").eq("is_active", True).execute()
    if not res.data:
        await message.answer("Hali hech qanday masjid masʼuli qoʻshilmagan.")
        return
    lines = ["<b>Roʻyxatdagi masjid masʼullari:</b>\n"]
    for i, a in enumerate(res.data, 1):
        m = a.get("mosques") or {}
        lines.append(f"{i}. <b>{a['full_name']}</b> ({a['role']}) — {m.get('name', '?')} [<code>{a['telegram_user_id']}</code>]")
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("masjidlar"))
async def cmd_masjidlar(message: Message):
    if message.from_user.id != SUPER_ADMIN_ID:
        return
    q = message.text.replace("/masjidlar", "").strip()
    query = supabase.table("mosques").select("name, slug, district_id").limit(20)
    if q:
        query = query.ilike("name", f"%{q}%")
    res = query.execute()
    if not res.data:
        await message.answer("Mos masjid topilmadi.")
        return
    lines = ["<b>Masjidlar (slug):</b>\n"]
    for m in res.data:
        lines.append(f"• {m['name']} → <code>{m['slug']}</code> ({m['district_id']})")
    lines.append("\n<i>Qidirish uchun: /masjidlar Novza</i>")
    await message.answer("\n".join(lines), parse_mode="HTML")


# ==================== MAS'UL UPDATE HANDLERS ====================

@router.callback_query(F.data.startswith("edit:"))
async def cb_edit_prayer(call: CallbackQuery, state: FSMContext):
    admin = get_admin_record(call.from_user.id)
    if not admin:
        await call.answer("Ruxsat yoʻq", show_alert=True)
        return
    key = call.data.split(":")[1]
    await state.update_data(mosque_id=admin["mosque_id"], admin_id=admin["id"], admin_role=admin["role"], prayer_key=key)

    if key == "all":
        await state.set_state(UpdateTimeState.waiting_all_times)
        await call.message.answer(
            "5 mahal jamoat vaqtini bitta xabarda boʻsh joy bilan yuboring:\n"
            "<code>Bomdod Peshin Asr Shom Xufton</code>\n\n"
            "Misol: <code>06:45 12:40 15:30 17:02 18:35</code>",
            parse_mode="HTML",
        )
    else:
        await state.set_state(UpdateTimeState.waiting_single_time)
        await call.message.answer(
            f"<b>{PRAYER_LABELS[key]}</b> jamoat vaqtini kiriting (masalan: <code>18:45</code>):",
            parse_mode="HTML",
        )
    await call.answer()


@router.message(UpdateTimeState.waiting_single_time)
async def handle_single_time(message: Message, state: FSMContext):
    if not is_valid_hhmm(message.text or ""):
        await message.answer("Vaqt formati notoʻgʻri. Iltimos, <code>18:45</code> koʻrinishida yuboring.", parse_mode="HTML")
        return

    data = await state.get_data()
    hhmm = normalize_hhmm(message.text)
    key = data["prayer_key"]
    now_iso = datetime.now(TASHKENT_TZ).isoformat()

    supabase.table("mosques").update(
        {
            key: hhmm,
            "last_updated_at": now_iso,
            "last_updated_by": f"{data['admin_role'].capitalize()} (Bot orqali)",
        }
    ).eq("id", data["mosque_id"]).execute()

    supabase.table("bot_update_logs").insert(
        {
            "mosque_id": data["mosque_id"],
            "admin_id": data["admin_id"],
            "raw_caption": message.text,
            "parsed_times": {key: hhmm},
            "applied_automatically": True,
        }
    ).execute()

    await state.clear()
    admin = get_admin_record(message.from_user.id)
    mosque = admin["mosques"]
    await message.answer(
        f"✅ <b>{PRAYER_LABELS[key]} → {hhmm}</b> qilib yangilandi! <b>Takbir</b> ilovasida barcha namozxonlarga darhol koʻrinadi.\n\n"
        + format_mosque_card(mosque),
        reply_markup=main_menu_kb(mosque),
        parse_mode="HTML",
    )


@router.message(UpdateTimeState.waiting_all_times)
async def handle_all_times(message: Message, state: FSMContext):
    tokens = re.findall(r"([01]?\d|2[0-3]):([0-5]\d)", message.text or "")
    if len(tokens) < 5:
        await message.answer(
            "5 ta vaqt topilmadi. Misol: <code>06:45 12:40 15:30 17:02 18:35</code>",
            parse_mode="HTML",
        )
        return

    vals = [f"{int(h):02d}:{int(m):02d}" for h, m in tokens[:5]]
    parsed = dict(zip(["bomdod", "peshin", "asr", "shom", "xufton"], vals))
    data = await state.get_data()
    now_iso = datetime.now(TASHKENT_TZ).isoformat()

    supabase.table("mosques").update(
        {
            **parsed,
            "last_updated_at": now_iso,
            "last_updated_by": f"{data['admin_role'].capitalize()} (Bot orqali)",
        }
    ).eq("id", data["mosque_id"]).execute()

    supabase.table("bot_update_logs").insert(
        {
            "mosque_id": data["mosque_id"],
            "admin_id": data["admin_id"],
            "raw_caption": message.text,
            "parsed_times": parsed,
            "applied_automatically": True,
        }
    ).execute()

    await state.clear()
    admin = get_admin_record(message.from_user.id)
    mosque = admin["mosques"]
    await message.answer(
        "✅ <b>5 mahal jamoat vaqti avtomatik yangilandi!</b>\n\n" + format_mosque_card(mosque),
        reply_markup=main_menu_kb(mosque),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "confirm:same")
async def cb_confirm_same(call: CallbackQuery):
    admin = get_admin_record(call.from_user.id)
    if not admin:
        await call.answer("Ruxsat yoʻq", show_alert=True)
        return
    now_iso = datetime.now(TASHKENT_TZ).isoformat()
    supabase.table("mosques").update(
        {
            "last_updated_at": now_iso,
            "last_updated_by": f"{admin['role'].capitalize()} (Tasdiqladi)",
        }
    ).eq("id", admin["mosque_id"]).execute()
    await call.answer("Rahmat! Bugungi sana bilan tasdiqlandi.", show_alert=True)
    await call.message.answer("✅ Alloh rozi boʻlsin! Namoz vaqtlari bugungi sana bilan <b>Takbir</b> ilovasida tasdiqlandi.", parse_mode="HTML")


@router.callback_query(F.data == "toggle:status")
async def cb_toggle_status(call: CallbackQuery):
    admin = get_admin_record(call.from_user.id)
    if not admin:
        await call.answer("Ruxsat yoʻq", show_alert=True)
        return
    mosque = admin["mosques"]
    new_status = "open" if mosque.get("status") == "renovation" else "renovation"
    note = "Vaqtinchalik taʼmirlash (remont)" if new_status == "renovation" else ""
    supabase.table("mosques").update(
        {
            "status": new_status,
            "status_note": note,
            "last_updated_at": datetime.now(TASHKENT_TZ).isoformat(),
        }
    ).eq("id", admin["mosque_id"]).execute()

    updated = get_admin_record(call.from_user.id)["mosques"]
    await call.message.edit_text(
        format_mosque_card(updated),
        reply_markup=main_menu_kb(updated),
        parse_mode="HTML",
    )
    await call.answer("Masjid holati yangilandi!")


# ==================== PHOTO OCR AUTO-UPDATE ====================

@router.message(F.photo)
async def handle_timetable_photo(message: Message, bot: Bot):
    admin = get_admin_record(message.from_user.id)
    if not admin:
        return

    if not GEMINI_API_KEY:
        await message.answer(
            "📸 Rasm qabul qilindi! Avtomatik oʻqish uchun <code>GEMINI_API_KEY</code> ulanmagan.\n"
            "Hozircha tugmalar orqali yoki <code>06:45 12:40 15:30 17:02 18:35</code> tarzida yuboring.",
            parse_mode="HTML",
        )
        return

    await message.answer("🔎 Jadval rasmi oʻqilmoqda, bir necha soniya kuting...")
    try:
        from google import genai
        from google.genai import types

        photo = message.photo[-1]
        file_info = await bot.get_file(photo.file_id)
        img_bytes = (await bot.download_file(file_info.file_path)).read()

        client = genai.Client(api_key=GEMINI_API_KEY)
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                (
                    "Extract the 5 daily congregational (jamoat) prayer times from this Uzbek mosque timetable photo. "
                    "Return ONLY valid JSON with keys: bomdod, peshin, asr, shom, xufton in HH:MM 24-hour format. "
                    "Use null for any time not visible."
                ),
            ],
        )
        raw = re.search(r"\{.*\}", resp.text or "", re.S)
        parsed = json.loads(raw.group(0)) if raw else {}
        valid_updates = {k: normalize_hhmm(v) for k, v in parsed.items() if k in PRAYER_LABELS and v and is_valid_hhmm(str(v))}

        if not valid_updates:
            await message.answer("Rasmdan vaqtlarni aniq oʻqib boʻlmadi. Iltimos, yorugʻroq qilib qayta oling yoki qoʻlda kiriting.")
            return

        now_iso = datetime.now(TASHKENT_TZ).isoformat()
        supabase.table("mosques").update(
            {
                **valid_updates,
                "last_updated_at": now_iso,
                "last_updated_by": f"{admin['role'].capitalize()} (Rasm orqali)",
            }
        ).eq("id", admin["mosque_id"]).execute()

        supabase.table("bot_update_logs").insert(
            {
                "mosque_id": admin["mosque_id"],
                "admin_id": admin["id"],
                "photo_file_id": photo.file_id,
                "parsed_times": valid_updates,
                "applied_automatically": True,
            }
        ).execute()

        mosque = get_admin_record(message.from_user.id)["mosques"]
        await message.answer(
            "✅ <b>Jadval rasmidan vaqtlar oʻqilib, Takbir ilovasida avtomatik yangilandi!</b>\n\n"
            + format_mosque_card(mosque),
            reply_markup=main_menu_kb(mosque),
            parse_mode="HTML",
        )
    except Exception as exc:
        logging.exception("OCR error: %s", exc)
        await message.answer("Rasmni oʻqishda xatolik boʻldi. Iltimos, tugmalar orqali kiriting.")


# ==================== 3-5 DAY AUTOMATIC REMINDER ====================

async def send_stale_reminders(bot: Bot):
    """Har kuni 10:00 da 4 kun davomida yangilanmagan masjid mas'ullariga eslatma yuboradi."""
    res = supabase.table("masjid_admins").select("*, mosques(*)").eq("is_active", True).execute()
    now = datetime.now(timezone.utc)
    for admin in res.data or []:
        mosque = admin.get("mosques")
        if not mosque:
            continue
        interval_days = mosque.get("reminder_interval_days") or 4
        last_up = datetime.fromisoformat(mosque["last_updated_at"].replace("Z", "+00:00"))
        if (now - last_up).days >= interval_days:
            try:
                await bot.send_message(
                    chat_id=admin["telegram_user_id"],
                    text=(
                        f"Assalomu alaykum, <b>{admin['full_name']}</b>!\n\n"
                        f"🕌 <b>{mosque['name']}</b> namoz vaqtlari oxirgi marta "
                        f"<b>{(now - last_up).days} kun oldin</b> yangilangan.\n"
                        f"Jamoat vaqtlari oʻzgarmadimi? Iltimos, bitta tugma bilan tasdiqlang yoki yangi jadval rasmini yuboring."
                    ),
                    reply_markup=main_menu_kb(mosque),
                    parse_mode="HTML",
                )
            except Exception as exc:
                logging.warning("Eslatma yuborilmadi (%s): %s", admin["telegram_user_id"], exc)



@router.message(Command("fikrlar"))
async def cmd_feedback_list(message: Message):
    if message.from_user.id != SUPER_ADMIN_ID:
        return
    rows = sb.table("feedback").select("*").order("created_at", desc=True).limit(10).execute().data or []
    if not rows:
        await message.answer("Hozircha yangi taklif yoki izohlar yoʻq.")
        return
    lines = ["<b>💬 Oxirgi 10 ta taklif va izoh:</b>\n"]
    for i, r in enumerate(rows, 1):
        sender = html.escape(str(r.get("sender_name") or "Foydalanuvchi"))
        cat = html.escape(str(r.get("category") or "Taklif"))
        msg = html.escape(str(r.get("message") or ""))
        ver = html.escape(str(r.get("app_version") or ""))
        lines.append(f"{i}. <b>{sender}</b> ({cat}{', v' + ver if ver else ''})\n{msg}")
    await message.answer("\n\n".join(lines), parse_mode="HTML")


async def forward_new_feedback(bot: Bot):
    if not SUPER_ADMIN_ID:
        return
    try:
        rows = (
            sb.table("feedback")
            .select("*")
            .eq("sent_to_telegram", False)
            .order("created_at")
            .limit(20)
            .execute()
            .data
            or []
        )
    except Exception as exc:
        logging.debug("Feedback tekshirishda xatolik: %s", exc)
        return

    for r in rows:
        sender = html.escape(str(r.get("sender_name") or "Foydalanuvchi"))
        cat = html.escape(str(r.get("category") or "Taklif"))
        msg = html.escape(str(r.get("message") or ""))
        ver = html.escape(str(r.get("app_version") or ""))
        text = (
            f"💬 <b>Yangi taklif / izoh</b>" + (f" (Takbir v{ver})" if ver else "") + "\n"
            f"👤 <b>Kimdan:</b> {sender}\n"
            f"🏷 <b>Turi:</b> {cat}\n\n"
            f"📝 {msg}"
        )
        try:
            await bot.send_message(chat_id=SUPER_ADMIN_ID, text=text, parse_mode="HTML")
            sb.table("feedback").update({"sent_to_telegram": True}).eq("id", r["id"]).execute()
        except Exception as exc:
            logging.warning("Taklif adminga yuborilmadi: %s", exc)


async def main():
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    scheduler = AsyncIOScheduler(timezone="Asia/Tashkent")
    scheduler.add_job(send_stale_reminders, "cron", hour=10, minute=0, args=[bot])
    scheduler.add_job(forward_new_feedback, "interval", seconds=15, args=[bot])
    scheduler.start()

    logging.info("Takbir Mas'ul Boti ishga tushdi!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
