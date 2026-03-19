import os
import re
import logging
import httpx
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SEVEN_API_KEY = os.getenv("SEVEN_API_KEY")
SEVEN_HLR_URL = "https://gateway.seven.io/api/hlr"

FLAG_MAP = {
    "UA": "🇺🇦", "US": "🇺🇸", "GB": "🇬🇧", "DE": "🇩🇪",
    "FR": "🇫🇷", "PL": "🇵🇱", "IT": "🇮🇹", "ES": "🇪🇸",
    "RO": "🇷🇴", "CZ": "🇨🇿", "SK": "🇸🇰", "HU": "🇭🇺",
}

def clean_phone(text: str) -> str:
    cleaned = re.sub(r"[^\d+]", "", text.strip())
    if not cleaned.startswith("+") and not cleaned.startswith("00"):
        cleaned = "+" + cleaned
    return cleaned

def flag(country_code: str) -> str:
    return FLAG_MAP.get((country_code or "").upper(), "🌍")

async def hlr_lookup(phone: str) -> dict:
    headers = {"X-Api-Key": SEVEN_API_KEY}
    params = {"number": phone, "json": 1}
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(SEVEN_HLR_URL, headers=headers, data=params)
        resp.raise_for_status()
        return resp.json()

def format_result(data: dict | list, raw_input: str) -> str:
    # seven.io повертає список або один об'єкт
    if isinstance(data, list):
        if not data:
            return f"❌ *Немає даних для номера* `{raw_input}`"
        record = data[0]
    else:
        record = data

    # Статус активності
    status = record.get("status", "")
    lookup = record.get("lookup_outcome", -1)
    reachable = record.get("reachable", "")

    # Визначаємо стан SIM
    if reachable == "reachable" or status == "active":
        sim_status = "✅ *SIM активна та в мережі*"
        sim_emoji = "🟢"
    elif reachable == "absent":
        sim_status = "🟡 *SIM зареєстрована, але поза мережею*\n_(телефон вимкнено або немає сигналу)_"
        sim_emoji = "🟡"
    elif reachable == "barred":
        sim_status = "🔴 *SIM заблокована оператором*"
        sim_emoji = "🔴"
    elif reachable in ("unknown", "") and lookup == 0:
        sim_status = "❌ *Номер не існує або не зареєстрований*"
        sim_emoji = "⚫"
    else:
        sim_status = "⚠️ *Статус невідомий*"
        sim_emoji = "⚪"

    # Деталі
    number = record.get("international_format_number") or record.get("number") or raw_input
    country_code = record.get("country_code", "")
    country_name = record.get("country_name", "Невідомо")
    carrier = record.get("current_carrier", {})
    original = record.get("original_carrier", {})

    carrier_name = carrier.get("name", "") if isinstance(carrier, dict) else ""
    carrier_country = carrier.get("country", country_code) if isinstance(carrier, dict) else country_code
    orig_name = original.get("name", "") if isinstance(original, dict) else ""

    ported = ""
    if orig_name and orig_name != carrier_name:
        ported = f"\n🔄 *Перенесено з:* {orig_name}"

    roaming = record.get("roaming", {})
    roaming_text = ""
    if isinstance(roaming, dict) and roaming.get("status") == "roaming":
        roaming_country = roaming.get("roaming_country_name", "")
        roaming_text = f"\n✈️ *Роумінг:* {roaming_country}"

    lines = [
        f"{sim_emoji} {sim_status}\n",
        f"📞 *Номер:* `{number}`",
        f"{flag(country_code)} *Країна:* {country_name}",
    ]
    if carrier_name:
        lines.append(f"📡 *Оператор:* {carrier_name}{ported}")
    if roaming_text:
        lines.append(roaming_text)

    return "\n".join(lines)


# --- Handlers ---

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 *Привіт! Я бот для HLR-перевірки номерів.*\n\n"
        "Надішліть номер телефону у міжнародному форматі:\n"
        "`+380991234567`\n\n"
        "Я перевірю *реальний стан SIM-карти* через мережу оператора:\n"
        "• 🟢 Активна та в мережі\n"
        "• 🟡 Зареєстрована, але поза мережею\n"
        "• 🔴 Заблокована\n"
        "• ⚫ Не існує\n\n"
        "/help — довідка",
        parse_mode="Markdown"
    )

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 *Довідка*\n\n"
        "Надішліть номер у будь-якому форматі:\n"
        "• `+380991234567`\n"
        "• `380991234567`\n"
        "• `+1 (555) 123-4567`\n\n"
        "*Що таке HLR lookup?*\n"
        "Реальний запит до бази оператора (Home Location Register). "
        "Показує чи активна SIM прямо зараз, на відміну від простої перевірки формату.\n\n"
        "⚡ *API:* seven.io\n"
        "💰 *Ліміт:* залежить від балансу акаунту",
        parse_mode="Markdown"
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    phone = clean_phone(text)

    if len(re.sub(r"[^\d]", "", phone)) < 7:
        await update.message.reply_text(
            "⚠️ Схоже, це не номер телефону.\n"
            "Надішліть номер, наприклад: `+380991234567`",
            parse_mode="Markdown"
        )
        return

    msg = await update.message.reply_text("🔍 Виконую HLR запит до оператора...")

    try:
        data = await hlr_lookup(phone)
        result = format_result(data, phone)
        await msg.edit_text(result, parse_mode="Markdown")
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error: {e}")
        if e.response.status_code == 401:
            await msg.edit_text("❌ Невірний API ключ seven.io. Перевірте налаштування.")
        elif e.response.status_code == 402:
            await msg.edit_text("❌ Недостатньо кредитів на акаунті seven.io.")
        else:
            await msg.edit_text(f"❌ Помилка API: {e.response.status_code}. Спробуйте пізніше.")
    except httpx.TimeoutException:
        await msg.edit_text("⏱️ Запит до оператора завис. Спробуйте ще раз.")
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        await msg.edit_text("❌ Сталася непередбачена помилка.")

def main():
    if not TELEGRAM_TOKEN:
        raise ValueError("TELEGRAM_TOKEN не встановлено!")
    if not SEVEN_API_KEY:
        raise ValueError("SEVEN_API_KEY не встановлено!")

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("HLR бот запущено...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
