import asyncio
import logging
import re
from typing import Optional, Dict, Any

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from app.config import load_bot_token, load_admin_ids
from app.db import DB, EntryData
from app.states import AddEntry, EditEntry, SendPhone, SearchState, DeleteEntry
from app.keyboards import (
    yes_no_kb,
    pending_request_kb,
    add_street_kb,
    add_house_kb,
    unit_type_kb,
    confirm_delete_kb,
    main_reply_kb,
    confirm_promote_kb,
)


router = Router()
db = DB()


def is_admin(tg_id: int) -> bool:
    # File-based admin list (instant privileges)
    admin_ids = load_admin_ids()
    return tg_id in admin_ids


def is_backoffice_or_admin(role: str) -> bool:
    return role in {"admin", "backoffice"}


def has_staff_power(tg_id: int, role: str) -> bool:
    # Treat listed admin IDs as admins immediately, even before DB role promotion
    return is_backoffice_or_admin(role) or is_admin(tg_id)


async def has_admin_power(tg_id: int) -> bool:
    # Admin if either in file list or role=admin in DB
    if is_admin(tg_id):
        return True
    u = await db.get_user_by_tg(tg_id)
    return bool(u and u["role"] == "admin")


# Phone numbers are stored as entered by the user (no masking)


@router.message(Command("start"))
async def cmd_start(message: Message):
    user = await db.ensure_user(
        tg_id=message.from_user.id,
        username=message.from_user.username or "",
        full_name=message.from_user.full_name or "",
    )
    # Promote to admin if present in admin_ids file
    if is_admin(message.from_user.id) and user["role"] != "admin":
        await db.set_user_role(message.from_user.id, "admin")
    # Role-aware start message: do not show staff commands here
    base = (
        "Привет! Я бот ворот. Доступные команды:\n"
        "— /add — заявка на добавление записи\n"
        "— /edit <id> — заявка на изменение записи\n"
        "— /my — показать мои записи\n"
        "— /help — справка"
    )
    role_for_kb = "admin" if (is_admin(message.from_user.id) or user["role"] == "admin") else user["role"]
    if user["role"] in {"admin", "backoffice"}:
        base += "\nУ вас расширенные права. Полный список в /help."
    await message.answer(base, reply_markup=main_reply_kb(role_for_kb))
    # If this user is admin (by file/DB) and not notified yet, send onboarding now
    if is_admin(message.from_user.id) or user["role"] == "admin":
        try:
            notified = await db.get_admin_notified(message.from_user.id)
        except Exception:
            notified = 0
        if not notified:
            await message.answer(
                "Вы назначены администратором. Команды админа:\n"
                "— /pending — заявки на утверждение\n"
                "— /export — экспорт базы в Excel/CSV\n"
                "— /set_role <tg_id> <user|admin|backoffice> — назначить роль\n"
                "— /set_service_chat — выполнить в чате обслуживающей компании\n"
                "— /send_add_phone, /send_remove_phone — стандартные сообщения"
            )
            try:
                await db.set_admin_notified(message.from_user.id, 1)
            except Exception:
                pass


@router.message(Command("help"))
async def cmd_help(message: Message):
    me = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    text = (
        "Справка (пользователь):\n"
        "— /add — подать заявку на добавление записи (админ утверждает)\n"
        "— /my — посмотреть свои записи\n"
    )
    if has_staff_power(message.from_user.id, me["role"]):
        text += (
            "\nСправка (админ/бэкофис):\n"
            "— /search <текст> — поиск по всей базе\n"
            "— /pending — список заявок (только админ)\n"
            "— /export — выгрузка всей базы\n"
            "— /delete <id> — удалить запись (только админ)\n"
            "— /set_role <tg_id> <роль> — назначить роль (только админ)\n"
            "— /set_service_chat — выполнить в чате обслуживающей компании\n"
            "— /send_add_phone, /send_remove_phone — стандартные сообщения"
        )
    role_for_kb = "admin" if is_admin(message.from_user.id) else me["role"]
    await message.answer(text, reply_markup=main_reply_kb(role_for_kb))


# -----------------
# Add entry (FSM)
# -----------------
@router.message(Command("add"))
async def cmd_add(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(AddEntry.house)
    await message.answer("Выберите улицу:", reply_markup=add_street_kb())


@router.callback_query(F.data.startswith("add:street:"))
async def cb_add_street(call: CallbackQuery, state: FSMContext):
    # Determine street
    street_key = call.data.split(":")[-1]
    if street_key == "leninskiy":
        street_name = "Ленинский проспект"
    else:
        street_name = "Малая Калужская"
    await state.update_data(street_key=street_key, street_name=street_name)
    await call.message.answer(f"Улица: {street_name}. Выберите дом:", reply_markup=add_house_kb(street_key))
    await call.answer()


@router.callback_query(F.data.startswith("add:house:"))
async def cb_add_house(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    street_name = data.get("street_name")
    if not street_name:
        await call.answer("Сначала выберите улицу", show_alert=True)
        return
    house_num = call.data.split(":")[-1]
    house_full = f"{street_name}, {house_num}"
    await state.update_data(house=house_full)
    # Move to unit_type selection via buttons
    await state.set_state(AddEntry.unit_type)
    await call.message.answer("Тип помещения:", reply_markup=unit_type_kb())
    await call.answer()


@router.callback_query(F.data.startswith("add:unit_type:"))
async def cb_add_unit_type(call: CallbackQuery, state: FSMContext):
    unit_type = call.data.split(":")[-1]
    if unit_type not in {"квартира", "нежилое"}:
        await call.answer("Некорректный тип", show_alert=True)
        return
    await state.update_data(unit_type=unit_type)
    await state.set_state(AddEntry.unit)
    await call.message.answer("Введите номер квартиры или название нежилого помещения:")
    await call.answer()


@router.message(AddEntry.house)
async def add_house(message: Message, state: FSMContext):
    await state.update_data(house=message.text.strip())
    await state.set_state(AddEntry.unit_type)
    await message.answer("Тип помещения: напишите 'квартира' или 'нежилое'")


@router.message(AddEntry.unit_type)
async def add_unit_type(message: Message, state: FSMContext):
    t = (message.text or "").strip().lower()
    if t not in {"квартира", "нежилое"}:
        await message.answer("Укажите 'квартира' или 'нежилое'")
        return
    await state.update_data(unit_type=t)
    await state.set_state(AddEntry.unit)
    await message.answer("Введите номер квартиры или название нежилого помещения:")


@router.message(AddEntry.unit)
async def add_unit(message: Message, state: FSMContext):
    await state.update_data(unit=message.text.strip())
    await state.set_state(AddEntry.car_make)
    await message.answer("Марка авто:")


@router.message(AddEntry.car_make)
async def add_car_make(message: Message, state: FSMContext):
    await state.update_data(car_make=message.text.strip())
    await state.set_state(AddEntry.car_model)
    await message.answer("Модель авто:")


@router.message(AddEntry.car_model)
async def add_car_model(message: Message, state: FSMContext):
    await state.update_data(car_model=message.text.strip())
    await state.set_state(AddEntry.plate)
    await message.answer("Госномер:")


@router.message(AddEntry.plate)
async def add_plate(message: Message, state: FSMContext):
    def normalize_plate(raw: str) -> str:
        s = re.sub(r"[\s-]+", "", raw or "")
        return s.upper()

    await state.update_data(plate=normalize_plate(message.text))
    await state.set_state(AddEntry.driver_name)
    await message.answer("ФИО водителя:")


@router.message(AddEntry.driver_name)
async def add_driver_name(message: Message, state: FSMContext):
    await state.update_data(driver_name=message.text.strip())
    await state.set_state(AddEntry.driver_phone)
    await message.answer("Номер телефона водителя:")


@router.message(AddEntry.driver_phone)
async def add_driver_phone(message: Message, state: FSMContext):
    await state.update_data(driver_phone=(message.text or "").strip())
    data = await state.get_data()
    try:
        ed = EntryData(
            house=data["house"],
            unit_type=data["unit_type"],
            unit=data["unit"],
            car_make=data["car_make"],
            car_model=data["car_model"],
            plate=data["plate"],
            driver_name=data["driver_name"],
            driver_phone=data["driver_phone"],
        )
    except KeyError as e:
        await message.answer(f"Не хватает данных ({e}). Попробуйте заново: /add")
        await state.clear()
        return
    await state.clear()

    user = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    req_id = await db.create_change_request(
        user_id=user["id"], action="create", target_entry_id=None, entry_data=ed.as_dict(), note=None
    )

    await message.answer(
        "Заявка создана и отправлена админам на утверждение. Номер заявки: #{id}".format(id=req_id)
    )

    # notify admins
    for admin in load_admin_ids():
        try:
            await message.bot.send_message(
                admin,
                f"Новая заявка #{req_id} от @{message.from_user.username or message.from_user.id}:\n"
                f"Дом: {ed.house}\nТип: {ed.unit_type}\nПомещение: {ed.unit}\n"
                f"Авто: {ed.car_make} {ed.car_model}\nНомер: {ed.plate}\n"
                f"Водитель: {ed.driver_name}\nТелефон: {ed.driver_phone}",
                reply_markup=pending_request_kb(req_id),
            )
        except Exception:
            pass


# -----------------
# Edit entry (FSM)
# -----------------
@router.message(Command("edit"))
async def cmd_edit(message: Message, state: FSMContext):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: /edit <id записи>. Список: /my")
        return
    try:
        entry_id = int(parts[1])
    except ValueError:
        await message.answer("id должен быть числом")
        return
    me = await db.ensure_user(message.from_user.id, message.from_user.username or "", message.from_user.full_name or "")
    my_entries = await db.list_user_entries(me["id"])
    if entry_id not in {e["id"] for e in my_entries}:
        await message.answer("Эта запись не принадлежит вам или не найдена.")
        return
    await state.clear()
    await state.update_data(entry_id=entry_id)
    await state.set_state(EditEntry.house)
    await message.answer("Введите дом (адрес):")


@router.message(EditEntry.house)
async def edit_house(message: Message, state: FSMContext):
    await state.update_data(house=message.text.strip())
    await state.set_state(EditEntry.unit_type)
    await message.answer("Тип помещения: 'квартира' или 'нежилое'")


@router.message(EditEntry.unit_type)
async def edit_unit_type(message: Message, state: FSMContext):
    t = (message.text or "").strip().lower()
    if t not in {"квартира", "нежилое"}:
        await message.answer("Укажите 'квартира' или 'нежилое'")
        return
    await state.update_data(unit_type=t)
    await state.set_state(EditEntry.unit)
    await message.answer("Введите номер/название помещения:")


@router.message(EditEntry.unit)
async def edit_unit(message: Message, state: FSMContext):
    await state.update_data(unit=message.text.strip())
    await state.set_state(EditEntry.car_make)
    await message.answer("Марка авто:")


@router.message(EditEntry.car_make)
async def edit_car_make(message: Message, state: FSMContext):
    await state.update_data(car_make=message.text.strip())
    await state.set_state(EditEntry.car_model)
    await message.answer("Модель авто:")


@router.message(EditEntry.car_model)
async def edit_car_model(message: Message, state: FSMContext):
    await state.update_data(car_model=message.text.strip())
    await state.set_state(EditEntry.plate)
    await message.answer("Госномер:")


@router.message(EditEntry.plate)
async def edit_plate(message: Message, state: FSMContext):
    s = re.sub(r"[\s-]+", "", message.text or "").upper()
    await state.update_data(plate=s)
    await state.set_state(EditEntry.driver_name)
    await message.answer("ФИО водителя:")


@router.message(EditEntry.driver_name)
async def edit_driver_name(message: Message, state: FSMContext):
    await state.update_data(driver_name=message.text.strip())
    await state.set_state(EditEntry.driver_phone)
    await message.answer("Номер телефона водителя:")


@router.message(EditEntry.driver_phone)
async def edit_driver_phone(message: Message, state: FSMContext):
    await state.update_data(driver_phone=(message.text or "").strip())
    data = await state.get_data()
    entry_id = data.get("entry_id")
    ed = EntryData(
        house=data["house"],
        unit_type=data["unit_type"],
        unit=data["unit"],
        car_make=data["car_make"],
        car_model=data["car_model"],
        plate=data["plate"],
        driver_name=data["driver_name"],
        driver_phone=data["driver_phone"],
    )
    await state.clear()
    me = await db.ensure_user(message.from_user.id, message.from_user.username or "", message.from_user.full_name or "")
    req_id = await db.create_change_request(
        user_id=me["id"], action="update", target_entry_id=int(entry_id), entry_data=ed.as_dict(), note=None
    )
    await message.answer(f"Заявка на изменение #{req_id} отправлена админам.")
    for admin in load_admin_ids():
        try:
            await message.bot.send_message(
                admin,
                f"Заявка #{req_id} на изменение записи {entry_id}",
                reply_markup=pending_request_kb(req_id),
            )
        except Exception:
            pass


# -----------------
# My entries
# -----------------
@router.message(Command("my"))
async def cmd_my(message: Message):
    user = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    entries = await db.list_user_entries(user["id"])
    if not entries:
        await message.answer("У вас нет записей.")
        return
    lines = []
    for e in entries:
        lines.append(
            f"#{e['id']}: {e['house']} | {e['unit_type']} {e['unit']} | {e['car_make']} {e['car_model']} | {e['plate']}"
        )
    await message.answer("\n".join(lines))


# -----------------
# Reply keyboard triggers
# -----------------
@router.message(F.text == "➕ Добавить запись")
async def btn_add(message: Message, state: FSMContext):
    await cmd_add(message, state)


@router.message(F.text == "🧾 Мои записи")
async def btn_my(message: Message):
    await cmd_my(message)


@router.message(F.text == "🔎 Поиск")
async def btn_search(message: Message, state: FSMContext):
    me = await db.ensure_user(message.from_user.id, message.from_user.username or "", message.from_user.full_name or "")
    if not has_staff_power(message.from_user.id, me["role"]):
        await message.answer("Доступно только для админ/бэкофис.")
        return
    await state.set_state(SearchState.query)
    await message.answer("Введите запрос для поиска (номер, телефон, ФИО, адрес)...")


@router.message(SearchState.query)
async def handle_search_query(message: Message, state: FSMContext):
    query = (message.text or "").strip()
    await state.clear()
    me = await db.ensure_user(message.from_user.id, message.from_user.username or "", message.from_user.full_name or "")
    if not has_staff_power(message.from_user.id, me["role"]):
        await message.answer("Доступно только для админ/бэкофис.")
        return
    if not query:
        await message.answer("Запрос пуст. Повторите поиск через кнопку ‘🔎 Поиск’.")
        return
    rows = await db.search_entries(query)
    if not rows:
        await message.answer("Ничего не найдено.")
        return
    lines = [
        f"#{r['id']}: {r['house']} | {r['unit_type']} {r['unit']} | {r['car_make']} {r['car_model']} | {r['plate']} | {r['driver_name']} | {r['driver_phone']}"
        for r in rows
    ]
    await message.answer("\n".join(lines[:50]))


@router.message(F.text == "📤 Экспорт")
async def btn_export(message: Message):
    await cmd_export(message)


@router.message(F.text == "🧺 Заявки")
async def btn_pending(message: Message):
    await cmd_pending(message)


@router.message(F.text == "🗑 Удалить запись")
async def btn_delete(message: Message, state: FSMContext):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    await state.set_state(DeleteEntry.entry_id)
    await message.answer("Введите id записи для удаления:")


@router.message(DeleteEntry.entry_id)
async def handle_delete_id(message: Message, state: FSMContext):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        await state.clear()
        return
    try:
        entry_id = int((message.text or "").strip())
    except ValueError:
        await message.answer("id должен быть числом. Повторите ввод или нажмите отмену.")
        return
    await state.clear()
    row = await db.get_entry(entry_id)
    if not row:
        await message.answer("Запись не найдена")
        return
    text = (
        f"Удалить запись #{row['id']}?\n"
        f"{row['house']} | {row['unit_type']} {row['unit']} | {row['car_make']} {row['car_model']} | {row['plate']}\n"
        f"{row['driver_name']} | {row['driver_phone']}"
    )
    await message.answer(text, reply_markup=confirm_delete_kb(row["id"]))


@router.message(F.text == "👑 Добавить админа")
async def btn_add_admin(message: Message):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    users = await db.list_non_admin_users(limit=50)
    if not users:
        await message.answer("Нет пользователей для назначения администратором.")
        return
    # Build inline keyboard with up to 2 buttons per row
    rows = []
    row = []
    for u in users:
        tg_id = u["tg_id"]
        name = u["full_name"] or (f"@{u['username']}" if u["username"] else str(tg_id))
        row.append(InlineKeyboardButton(text=name, callback_data=f"promote:pick:{tg_id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    await message.answer("Выберите пользователя для назначения администратором:", reply_markup=kb)


@router.callback_query(F.data.startswith("promote:pick:"))
async def cb_promote_pick(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    try:
        tg_id = int(call.data.split(":")[2])
    except Exception:
        await call.answer("Некорректные данные", show_alert=True)
        return
    u = await db.get_user_by_tg(tg_id)
    name = (u and (u["full_name"] or (f"@{u['username']}" if u["username"] else str(tg_id)))) or str(tg_id)
    await call.message.answer(f"Сделать {name} администратором?", reply_markup=confirm_promote_kb(tg_id))
    await call.answer()


@router.callback_query(F.data.startswith("promote:yes:"))
async def cb_promote_yes(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    try:
        tg_id = int(call.data.split(":")[2])
    except Exception:
        await call.answer("Некорректные данные", show_alert=True)
        return
    await db.ensure_user(tg_id, username="", full_name="")
    await db.set_user_role(tg_id, "admin")
    # Send onboarding to new admin
    try:
        await call.bot.send_message(
            tg_id,
            (
                "Вы назначены администратором. Команды админа:\n"
                "— /pending — заявки на утверждение\n"
                "— /export — экспорт базы в Excel/CSV\n"
                "— /delete <id> — удалить запись\n"
                "— /set_role <tg_id> <user|admin|backoffice> — назначить роль\n"
                "— /set_service_chat — выполнить в чате обслуживающей компании\n"
                "— /send_add_phone, /send_remove_phone — стандартные сообщения"
            ),
        )
        await db.set_admin_notified(tg_id, 1)
    except Exception:
        pass
    await call.answer("Назначен администратором")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data.startswith("promote:no:"))
async def cb_promote_no(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    await call.answer("Отменено")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.message(F.text == "✏️ Изменить запись")
async def btn_edit(message: Message, state: FSMContext):
    user = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    entries = await db.list_user_entries(user["id"])
    if not entries:
        await message.answer("У вас нет записей для изменения.")
        return
    # Build inline list of user entries to pick
    buttons = []
    for e in entries[:50]:
        label = f"#{e['id']}: {e['house']} | {e['unit_type']} {e['unit']} | {e['plate']}"
        buttons.append([InlineKeyboardButton(text=label, callback_data=f"edit:pick:{e['id']}")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    await message.answer("Выберите запись для изменения:", reply_markup=kb)


@router.message(EditEntry.entry_id)
async def handle_edit_id(message: Message, state: FSMContext):
    try:
        entry_id = int((message.text or "").strip())
    except ValueError:
        await message.answer("id должен быть числом. Повторите ввод.")
        return
    me = await db.ensure_user(message.from_user.id, message.from_user.username or "", message.from_user.full_name or "")
    my_entries = await db.list_user_entries(me["id"])
    if entry_id not in {e["id"] for e in my_entries}:
        await message.answer("Эта запись не принадлежит вам или не найдена.")
        await state.clear()
        return
    await state.update_data(entry_id=entry_id)
    await state.set_state(EditEntry.house)
    await message.answer("Введите дом (адрес):")


@router.callback_query(F.data.startswith("edit:pick:"))
async def cb_edit_pick(call: CallbackQuery, state: FSMContext):
    try:
        entry_id = int(call.data.split(":")[2])
    except Exception:
        await call.answer("Некорректные данные", show_alert=True)
        return
    # Verify ownership
    row = await db.get_entry(entry_id)
    me = await db.ensure_user(call.from_user.id, call.from_user.username or "", call.from_user.full_name or "")
    if not row or row.get("created_by") != me["id"]:
        await call.answer("Эта запись не принадлежит вам.", show_alert=True)
        return
    # Start edit FSM at first field, showing current value
    await state.update_data(entry_id=entry_id)
    await state.set_state(EditEntry.house)
    cur_house = row["house"] or ""
    await call.message.answer(f"Введите дом (адрес). Текущее: {cur_house}")
    await call.answer()


@router.message(F.text == "➕ Телефон в базы ворот")
async def btn_send_add_phone(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(kind="add")
    await state.set_state(SendPhone.phone)
    await message.answer("Укажите номер телефона для добавления:")


@router.message(F.text == "➖ Телефон из баз ворот")
async def btn_send_remove_phone(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(kind="remove")
    await state.set_state(SendPhone.phone)
    await message.answer("Укажите номер телефона для удаления:")


# -----------------
# Search
# -----------------
@router.message(Command("search"))
async def cmd_search(message: Message):
    parts = (message.text or "").split(maxsplit=1)
    query = parts[1].strip() if len(parts) > 1 else ""
    me = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    if not has_staff_power(message.from_user.id, me["role"]):
        await message.answer("Доступно только для админ/бэкофис.")
        return
    if not query:
        await message.answer("Укажите запрос: /search Иванов или /search A123BC")
        return
    rows = await db.search_entries(query)
    if not rows:
        await message.answer("Ничего не найдено.")
        return
    lines = [
        f"#{r['id']}: {r['house']} | {r['unit_type']} {r['unit']} | {r['car_make']} {r['car_model']} | {r['plate']} | {r['driver_name']} | {r['driver_phone']}"
        for r in rows
    ]
    await message.answer("\n".join(lines[:50]))


# -----------------
# Pending approvals
# -----------------
@router.message(Command("pending"))
async def cmd_pending(message: Message):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для админов.")
        return
    items = await db.list_pending_requests(limit=20)
    if not items:
        await message.answer("Нет заявок в ожидании.")
        return
    for req in items:
        ed = req["entry_data"] or {}
        text = (
            f"Заявка #{req['id']} ({req['action']}) от user_id={req['user_id']}\n"
            f"Дом: {ed.get('house','?')} | Тип: {ed.get('unit_type','?')} | Помещение: {ed.get('unit','?')}\n"
            f"Авто: {ed.get('car_make','?')} {ed.get('car_model','?')} | Номер: {ed.get('plate','?')}\n"
            f"Водитель: {ed.get('driver_name','?')} | Телефон: {ed.get('driver_phone','?')}"
        )
        await message.answer(text, reply_markup=pending_request_kb(req["id"]))


@router.callback_query(F.data.startswith("apr:"))
async def cb_approve(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    req_id = int(call.data.split(":", 1)[1])
    res = await db.approve_request(req_id, approver_tg_id=call.from_user.id)
    await call.answer("Утверждено")
    await call.message.edit_reply_markup(reply_markup=None)

    # Notify author
    if res and res.get("author_tg_id"):
        try:
            await call.bot.send_message(
                res["author_tg_id"],
                f"Ваша заявка #{req_id} утверждена.",
            )
        except Exception:
            pass


@router.callback_query(F.data.startswith("rej:"))
async def cb_reject(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    req_id = int(call.data.split(":", 1)[1])
    await db.reject_request(req_id, approver_tg_id=call.from_user.id, note=None)
    await call.answer("Отклонено")
    await call.message.edit_reply_markup(reply_markup=None)


# -----------------
# Export
# -----------------
@router.message(Command("export"))
async def cmd_export(message: Message):
    me = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    if not has_staff_power(message.from_user.id, me["role"]):
        await message.answer("Доступно только для админ/бэкофис.")
        return
    path, kind = await db.export_entries()
    # Send to all admins in private with initiator signature
    initiator = (
        f"@{message.from_user.username}" if message.from_user.username else f"tg_id={message.from_user.id}"
    )
    caption = f"Экспорт ({kind}). Запросил: {initiator}"

    errs = 0
    for admin_id in load_admin_ids():
        try:
            await message.bot.send_document(admin_id, FSInputFile(path), caption=caption)
        except Exception:
            errs += 1
    # Also acknowledge to requester
    if errs:
        await message.answer(
            f"Файл отправлен админам, но {errs} доставок не удалось выполнить."
        )
    else:
        await message.answer("Файл экспорта отправлен в личные сообщения всем администраторам.")


# -----------------
# Roles
# -----------------
@router.message(Command("set_role"))
async def cmd_set_role(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("Только админ.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Используйте: /set_role <tg_id> <user|admin|backoffice>")
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("tg_id должен быть числом.")
        return
    role = parts[2].lower()
    if role not in {"user", "admin", "backoffice"}:
        await message.answer("Роль: user|admin|backoffice")
        return
    await db.set_user_role(target_id, role)
    await message.answer("Готово")


# -----------------
# Service chat setup
# -----------------
@router.message(Command("set_service_chat"))
async def cmd_set_service_chat(message: Message):
    me = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    if not has_staff_power(message.from_user.id, me["role"]):
        await message.answer("Только админ/бэкофис.")
        return
    # Prefer setting from within target chat
    chat_id = message.chat.id
    await db.set_service_chat_id(chat_id)
    await message.answer(f"Сервисный чат установлен: {chat_id}")


# -----------------
# Standard messages (add/remove phone)
# -----------------
@router.message(Command("send_add_phone"))
async def cmd_send_add_phone(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(kind="add")
    await state.set_state(SendPhone.phone)
    await message.answer("Укажите номер телефона для добавления:")


@router.message(Command("send_remove_phone"))
async def cmd_send_remove_phone(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(kind="remove")
    await state.set_state(SendPhone.phone)
    await message.answer("Укажите номер телефона для удаления:")


@router.message(SendPhone.phone)
async def send_phone_phone(message: Message, state: FSMContext):
    phone = (message.text or "").strip()
    data = await state.get_data()
    kind = data.get("kind", "add")
    await state.clear()

    me = await db.ensure_user(
        message.from_user.id, message.from_user.username or "", message.from_user.full_name or ""
    )
    service_chat_id = await db.get_service_chat_id()

    if has_staff_power(message.from_user.id, me["role"]) and service_chat_id:
        text = (
            f"Стандартный запрос от @{message.from_user.username or message.from_user.id}:\n"
            f"Просьба {'добавить' if kind=='add' else 'удалить'} номер телефона {phone} в базы ворот."
        )
        try:
            await message.bot.send_message(service_chat_id, text)
            await message.answer("Сообщение отправлено в обслуживающую компанию.")
            return
        except Exception as e:
            await message.answer(f"Не удалось отправить в сервисный чат: {e}. Будет создана заявка.")

    # create approval request for regular users or when service chat not set
    req_id = await db.create_change_request(
        user_id=me["id"],
        action="send_msg",
        target_entry_id=None,
        entry_data={"kind": kind, "phone": phone},
        note=None,
    )
    await message.answer(f"Заявка на отправку сообщения создана и отправлена админам. #{req_id}")
    for admin in load_admin_ids():
        try:
            await message.bot.send_message(
                admin,
                f"Заявка #{req_id} на {'добавление' if kind=='add' else 'удаление'} телефона: {phone}",
                reply_markup=pending_request_kb(req_id),
            )
        except Exception:
            pass


async def on_startup(bot: Bot):
    await db.init()
    # Ensure listed admins have admin role
    for aid in load_admin_ids():
        await db.ensure_user(aid, username="", full_name="")
        await db.set_user_role(aid, "admin")
        notified = await db.get_admin_notified(aid)
        if not notified:
            try:
                await bot.send_message(
                    aid,
                    (
                        "Вы назначены администратором. Команды админа:\n"
                        "— /pending — заявки на утверждение\n"
                        "— /export — экспорт базы в Excel/CSV\n"
                        "— /delete <id> — удалить запись\n"
                        "— /set_role <tg_id> <user|admin|backoffice> — назначить роль\n"
                        "— /set_service_chat — выполнить в чате обслуживающей компании\n"
                        "— /send_add_phone, /send_remove_phone — стандартные сообщения"
                    ),
                )
                await db.set_admin_notified(aid, 1)
            except Exception:
                # Ignore DM failures (user didn't start bot yet)
                pass


# -----------------
# Admin delete entry
# -----------------
@router.message(Command("delete"))
async def cmd_delete(message: Message):
    # Only admins (not backoffice)
    if not is_admin(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: /delete <id>")
        return
    try:
        entry_id = int(parts[1])
    except ValueError:
        await message.answer("id должен быть числом")
        return
    row = await db.get_entry(entry_id)
    if not row:
        await message.answer("Запись не найдена")
        return
    text = (
        f"Удалить запись #{row['id']}?\n"
        f"{row['house']} | {row['unit_type']} {row['unit']} | {row['car_make']} {row['car_model']} | {row['plate']}\n"
        f"{row['driver_name']} | {row['driver_phone']}"
    )
    await message.answer(text, reply_markup=confirm_delete_kb(row["id"]))


@router.callback_query(F.data.startswith("del:"))
async def cb_delete(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    _, choice, sid = call.data.split(":", 2)
    try:
        entry_id = int(sid)
    except ValueError:
        await call.answer("Некорректный id", show_alert=True)
        return
    if choice == "no":
        await call.answer("Отменено")
        await call.message.edit_reply_markup(reply_markup=None)
        return
    row = await db.get_entry(entry_id)
    if not row:
        await call.answer("Запись уже отсутствует")
        await call.message.edit_reply_markup(reply_markup=None)
        return
    await db.delete_entry(entry_id)
    await call.answer("Удалено")
    try:
        await call.message.edit_text(f"Запись #{entry_id} удалена администратором.")
    except Exception:
        await call.message.edit_reply_markup(reply_markup=None)


async def main():
    logging.basicConfig(level=logging.INFO)
    token = load_bot_token()
    if not token:
        raise RuntimeError("Укажите токен бота в config/bot_token.txt")
    bot = Bot(token=token)
    dp = Dispatcher()
    dp.include_router(router)
    dp.startup.register(on_startup)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
