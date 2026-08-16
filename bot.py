import asyncio
import logging
import os
import re
from datetime import date, datetime

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
from supabase import create_client, Client

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
USER_ID = "me"  # однопользовательский бот — тот же ключ, что и в дашборде

sb: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

logging.basicConfig(level=logging.INFO)

CATS = ["Работа", "Спорт", "Питание", "Финансы", "Быт"]
HABITS = [
    ("work", "Работа: 3 приоритета"),
    ("sport", "Спорт: тренировка 30+ мин"),
    ("food", "Питание: без срывов"),
    ("fin", "Финансы: записал траты"),
    ("sleep", "Сон: отбой до 23:00"),
    ("home", "Быт: порядок"),
]
TRAINING_DAYS = [
    "Ноги + кор",
    "Спина + бицепс",
    "Грудь + плечи + трицепс",
    "Функционал + пресс",
]
CAL_TARGET = 2400
PROTEIN_TARGET = 180


def today_str() -> str:
    return date.today().isoformat()


# ---------- работа с Supabase (та же key-value модель, что и в дашборде) ----------

async def get_state(key: str, default):
    def _run():
        res = (
            sb.table("app_state")
            .select("value")
            .eq("user_id", USER_ID)
            .eq("key", key)
            .maybe_single()
            .execute()
        )
        return res.data["value"] if res.data else default

    return await asyncio.to_thread(_run)


async def set_state(key: str, value):
    def _run():
        sb.table("app_state").upsert(
            {"user_id": USER_ID, "key": key, "value": value}
        ).execute()

    await asyncio.to_thread(_run)


# ---------- команды ----------

HELP_TEXT = (
    "Команды:\n"
    "/ves 132.5 — записать вес\n"
    "/eda Курица гриль 250 40 — еда (название, ккал, [белки])\n"
    "/trenirovka 1 Жим ногами 80 4 12 — тренировка (номер дня 1-4, упражнение, вес, подходы, повторы)\n"
    "/privychki — отметить привычки на сегодня\n"
    "/segodnya — сводка за сегодня"
)


@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer("Погнали. Вот что я умею:\n\n" + HELP_TEXT)


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT)


@dp.message(Command("ves"))
async def cmd_weight(message: Message):
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Формат: /ves 132.5")
        return
    try:
        weight = float(args[1].replace(",", "."))
    except ValueError:
        await message.answer("Не понял число. Формат: /ves 132.5")
        return

    weights = await get_state("weight-log", [])
    t = today_str()
    weights = [w for w in weights if w["date"] != t]
    weights.append({"date": t, "weight": weight})
    weights.sort(key=lambda w: w["date"])
    await set_state("weight-log", weights)

    note = ""
    if len(weights) >= 2:
        lost = weights[0]["weight"] - weights[-1]["weight"]
        note = f"\nС начала: {'−' if lost >= 0 else '+'}{abs(lost):.1f} кг"
    await message.answer(f"Вес {weight} кг записан на {t}.{note}")


@dp.message(Command("eda"))
async def cmd_food(message: Message):
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Формат: /eda Курица гриль 250 40  (название, ккал, [белки])")
        return
    m = re.match(r"^(.*?)\s+([\d.]+)(?:\s+([\d.]+))?$", args[1].strip())
    if not m:
        await message.answer("Не понял формат. Пример: /eda Овсянка с бананом 350 12")
        return
    name, cal, protein = m.group(1), float(m.group(2)), float(m.group(3) or 0)

    food = await get_state("food-log", {})
    t = today_str()
    food.setdefault(t, []).append(
        {"id": os.urandom(4).hex(), "name": name, "cal": cal, "protein": protein}
    )
    await set_state("food-log", food)

    eaten = sum(f["cal"] for f in food[t])
    eaten_protein = sum(f["protein"] for f in food[t])
    await message.answer(
        f"Записал: {name} — {cal:.0f} ккал, {protein:.0f} г белка.\n"
        f"Сегодня: {eaten:.0f}/{CAL_TARGET} ккал, белки {eaten_protein:.0f}/{PROTEIN_TARGET} г"
    )


@dp.message(Command("trenirovka"))
async def cmd_workout(message: Message):
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        days_list = "\n".join(f"{i+1}. {d}" for i, d in enumerate(TRAINING_DAYS))
        await message.answer(
            "Формат: /trenirovka 1 Жим ногами 80 4 12  (день, упражнение, вес, подходы, повторы)\n\n"
            + days_list
        )
        return
    m = re.match(r"^(\d+)\s+(.*?)\s+([\d.]+)\s+(\d+)\s+(\d+)$", args[1].strip())
    if not m:
        await message.answer("Не понял формат. Пример: /trenirovka 2 Тяга блока 60 4 12")
        return
    day_num, exercise, weight, sets, reps = m.groups()
    day_idx = int(day_num) - 1
    if not (0 <= day_idx < len(TRAINING_DAYS)):
        await message.answer("День должен быть от 1 до 4.")
        return
    day_label = TRAINING_DAYS[day_idx]

    workouts = await get_state("workout-log", [])
    workouts.append(
        {
            "id": os.urandom(4).hex(),
            "date": today_str(),
            "day": day_label,
            "exercise": exercise,
            "weight": float(weight),
            "sets": int(sets),
            "reps": int(reps),
        }
    )
    await set_state("workout-log", workouts)
    await message.answer(f"Записал: {day_label} — {exercise}, {weight} кг, {sets}×{reps}.")


def habits_keyboard(today_habits: dict) -> InlineKeyboardMarkup:
    rows = []
    for hid, label in HABITS:
        mark = "✅" if today_habits.get(hid) else "⬜"
        rows.append([InlineKeyboardButton(text=f"{mark} {label}", callback_data=f"habit:{hid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(Command("privychki"))
async def cmd_habits(message: Message):
    habits = await get_state("habits-log", {})
    today_habits = habits.get(today_str(), {})
    await message.answer("Отметь, что сделал сегодня:", reply_markup=habits_keyboard(today_habits))


@dp.callback_query(F.data.startswith("habit:"))
async def cb_toggle_habit(callback: CallbackQuery):
    hid = callback.data.split(":", 1)[1]
    habits = await get_state("habits-log", {})
    t = today_str()
    habits.setdefault(t, {})
    habits[t][hid] = 0 if habits[t].get(hid) else 1
    await set_state("habits-log", habits)
    await callback.message.edit_reply_markup(reply_markup=habits_keyboard(habits[t]))
    await callback.answer()


@dp.message(Command("segodnya"))
async def cmd_today(message: Message):
    t = today_str()
    tasks = (await get_state("day-tasks", {})).get(t, [])
    done_tasks = sum(1 for x in tasks if x.get("done"))

    food = (await get_state("food-log", {})).get(t, [])
    eaten = sum(f["cal"] for f in food)
    protein = sum(f["protein"] for f in food)

    habits = (await get_state("habits-log", {})).get(t, {})
    done_habits = sum(1 for v in habits.values() if v)

    weights = await get_state("weight-log", [])
    weight_line = f"{weights[-1]['weight']} кг" if weights else "нет записей"

    await message.answer(
        f"Сводка за {t}:\n"
        f"Задачи: {done_tasks}/{len(tasks)}\n"
        f"Калории: {eaten:.0f}/{CAL_TARGET} ккал, белки {protein:.0f}/{PROTEIN_TARGET} г\n"
        f"Привычки: {done_habits}/{len(HABITS)}\n"
        f"Вес: {weight_line}"
    )


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
