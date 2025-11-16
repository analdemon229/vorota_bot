import asyncio
import logging
import re
from collections import defaultdict
from typing import Optional, Dict, Any

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from app.config import load_bot_token, load_admin_ids, load_backoffice_ids, load_house_admins
from app.db import DB, EntryData
from app.states import AddEntry, EditEntry, SendPhone, SearchState, PhoneLookup, DeleteEntry
from app.keyboards import (
    yes_no_kb,
    pending_request_kb,
    add_street_kb,
    add_house_kb,
    unit_type_kb,
    confirm_delete_kb,
    confirm_delete_all_kb,
    delete_search_kb,
    main_reply_kb,
    confirm_promote_kb,
    tasks_done_kb,
)


router = Router()
db = DB()

ADD_ENTRY_BUTTONS = {"➕ Добавить запись", "Добавить запись"}
MY_ENTRIES_BUTTONS = {"🧾 Мои записи", "Мои записи"}
ADD_PHONE_BUTTONS = {"➕ Добавить телефон в базу", "Добавить телефон в базу"}
REMOVE_PHONE_BUTTONS = {"➖ Удалить телефон из базы", "Удалить телефон из базы"}
SEARCH_BUTTONS = {"🔎 Поиск", "Поиск"}
EXPORT_BUTTONS = {"📤 Экспорт", "Экспорт"}
PENDING_BUTTONS = {"🧺 Заявки", "Заявки"}
DELETE_BUTTONS = {"🗑 Удалить запись", "Удалить запись"}
ADD_ADMIN_BUTTONS = {"👑 Добавить админа", "Добавить админа"}
SEND_TASKS_BUTTONS = {"Отправить заявки", "Отправить телефоны"}
TASKS_DONE_BUTTONS = {"Изменения внесены"}

def is_super_admin(tg_id: int) -> bool:
    admin_ids = load_admin_ids()
    return tg_id in admin_ids


def is_backoffice_or_admin(role: str) -> bool:
    return role in {"admin", "house_admin", "backoffice"}


def has_staff_power(tg_id: int, role: str) -> bool:
    return is_backoffice_or_admin(role) or is_super_admin(tg_id)


async def has_admin_power(tg_id: int) -> bool:
    if is_super_admin(tg_id):
        return True
    u = await db.get_user_by_tg(tg_id)
    return bool(u and u["role"] in {"admin", "house_admin"})


async def get_managed_houses(tg_id: int) -> set[str]:
    if is_super_admin(tg_id):
        return set()
    houses = await db.get_house_admin_houses(tg_id)
    return {str(h) for h in houses if h}


async def can_manage_house(tg_id: int, house_number: Optional[str]) -> bool:
    if not house_number:
        return is_super_admin(tg_id)
    if is_super_admin(tg_id):
        return True
    houses = await get_managed_houses(tg_id)
    return house_number in houses


async def can_manage_request(tg_id: int, req: Dict[str, Any]) -> bool:
    action = req.get("action")
    if action in {"create", "update", "delete"}:
        return await can_manage_house(tg_id, request_house_number(req))
    if action in {"phone_add", "phone_remove", "send_msg"}:
        return is_super_admin(tg_id)
    return is_super_admin(tg_id)


async def filter_entries_for_user(entries: list[Any], tg_id: int) -> list[Any]:
    if is_super_admin(tg_id):
        return entries
    user = await db.get_user_by_tg(tg_id)
    if user and user["role"] == "admin":
        return entries
    houses = await get_managed_houses(tg_id)
    if not houses:
        return []
    return [row for row in entries if row_house_number(row) in houses]


def format_entry_text(row: Any) -> str:
    return (
        f"Запись #{row['id']}:\n"
        f"{row['house']} | {row['unit_type']} {row['unit']} | {row['car_make']} {row['car_model']} | {row['plate']}\n"
        f"{row['driver_name']} | {row['driver_phone']}"
    )


async def send_delete_confirmation(send_callable, row: Any) -> None:
    await send_callable(format_entry_text(row), reply_markup=confirm_delete_kb(row["id"]))


async def show_delete_options(target_message: Message) -> None:
    await target_message.answer("Выберите способ поиска для удаления:", reply_markup=delete_search_kb())


def format_entry_tasks_message(tasks: list[Dict[str, Any]]) -> str:
    lines = []
    for task in tasks:
        data = task.get("entry_data") or {}
        action = task.get("action")
        base = (
            f"{data.get('house', '?')} | {data.get('unit_type', '?')} {data.get('unit', '?')} | "
            f"{data.get('car_make', '')} {data.get('car_model', '')}".strip()
        )
        plate = data.get("plate") or "?"
        driver = data.get("driver_name") or "?"
        phone = data.get("driver_phone") or "?"
        if action == "create":
            prefix = "Добавить"
        elif action == "update":
            prefix = f"Изменить запись #{task.get('target_entry_id')}"
        else:
            prefix = f"Удалить запись #{task.get('target_entry_id')}"
        lines.append(f"{prefix}: {base} | {plate} | {driver} | {phone}")
    header = "Заявки по автомобилям:\n"
    return header + ("\n".join(lines) if lines else "нет заявок")


def format_phone_tasks_message(tasks: list[Dict[str, Any]]) -> str:
    lines = []
    for task in tasks:
        action = "Добавить" if task.get("action") == "phone_add" else "Удалить"
        phone = task.get("phone") or "?"
        full_name = task.get("full_name") or ""
        username = task.get("username")
        tg_id = task.get("tg_id")
        user_desc = full_name.strip() or (f"@{username}" if username else f"tg_id={tg_id}")
        lines.append(f"{action}: {phone} — {user_desc}")
    header = "Заявки по телефонам:\n"
    return header + ("\n".join(lines) if lines else "нет заявок")


def extract_house_number_from_entry(data: Dict[str, Any]) -> str:
    if not data:
        return ""
    house_number = data.get("house_number")
    if house_number:
        return str(house_number)
    house = data.get("house") or ""
    m = re.search(r"\d+", house)
    return m.group(0) if m else ""


def request_house_number(req: Dict[str, Any]) -> str:
    return extract_house_number_from_entry(req.get("entry_data") or {})


def row_house_number(row: Any) -> str:
    try:
        value = row["house_number"]
    except Exception:
        value = None
    if value:
        return str(value)
    house = None
    try:
        house = row["house"]
    except Exception:
        pass
    if house:
        m = re.search(r"\d+", str(house))
        if m:
            return m.group(0)
    return ""


def parse_address_input(text: str) -> Optional[tuple[str, str]]:
    if not text:
        return None
    parts = [p.strip() for p in text.split(",", 1)]
    if len(parts) != 2:
        return None
    street, number = parts
    if not street or not number:
        return None
    return street, number


async def complete_dispatch_tasks() -> Dict[str, Any]:
    entry_rows = await db.list_entry_tasks(status=1)
    phone_rows = await db.list_phone_tasks(status=1)
    entry_tasks = [dict(row) for row in entry_rows]
    phone_tasks = [dict(row) for row in phone_rows]
    if not entry_tasks and not phone_tasks:
        return {"ok": False, "message": "Нет отправленных заявок для подтверждения."}

    entry_processed: list[int] = []
    entry_stats = {"create": 0, "update": 0, "delete": 0}
    for task in entry_tasks:
        data = task.get("entry_data") or {}
        action = task.get("action")
        target_id = task.get("target_entry_id")
        try:
            if action == "create":
                await db.insert_entry(data, created_by=task.get("user_id"))
                entry_stats["create"] += 1
            elif action == "update" and target_id:
                await db.update_entry(target_id, data)
                entry_stats["update"] += 1
            elif action == "delete" and target_id:
                await db.delete_entry(target_id)
                entry_stats["delete"] += 1
        except Exception:
            continue
        entry_processed.append(task["id"])
    if entry_processed:
        await db.delete_entry_tasks(entry_processed)

    phone_processed: list[int] = []
    phone_stats = {"add": 0, "remove": 0}
    for task in phone_tasks:
        user_id = task.get("user_id")
        if not user_id:
            continue
        try:
            if task["action"] == "phone_add":
                await db.set_user_phone(user_id, task.get("phone"))
                phone_stats["add"] += 1
            else:
                await db.set_user_phone(user_id, None)
                phone_stats["remove"] += 1
        except Exception:
            continue
        phone_processed.append(task["id"])
    if phone_processed:
        await db.delete_phone_tasks(phone_processed)

    parts = []
    if entry_processed:
        parts.append(
            "Авто: добавлено {create}, обновлено {update}, удалено {delete}".format(**entry_stats)
        )
    if phone_processed:
        parts.append(
            f"Телефоны: добавлено {phone_stats['add']}, удалено {phone_stats['remove']}"
        )
    message = "\n".join(parts) if parts else "Нет обработанных заявок."
    return {"ok": True, "message": message}



@router.message(Command("start"))
async def cmd_start(message: Message):
    user = await db.ensure_user(
        tg_id=message.from_user.id,
        username=message.from_user.username or "",
        full_name=message.from_user.full_name or "",
    )
    role = user["role"]
    if is_super_admin(message.from_user.id) and role != "admin":
        await db.set_user_role(message.from_user.id, "admin")
        role = "admin"
    elif message.from_user.id in load_backoffice_ids() and role != "backoffice":
        await db.set_user_role(message.from_user.id, "backoffice")
        role = "backoffice"
    else:
        house_map = load_house_admins()
        houses = [
            str(house).strip()
            for house, ids in house_map.items()
            if message.from_user.id in ids and str(house).strip()
        ]
        if houses and role != "house_admin":
            await db.set_user_role(message.from_user.id, "house_admin")
            await db.set_house_admin_houses(message.from_user.id, houses)
            role = "house_admin"
    base = (
        "Привет! Я бот ворот. Доступные команды:\n"
        "— /add — заявка на добавление записи\n"
        "— /edit <id> — заявка на изменение записи\n"
        "— /my — показать мои записи\n"
        "— /help — справка"
    )
    role_for_kb = "admin" if (is_super_admin(message.from_user.id) or role in {"admin", "house_admin"}) else role
    if role in {"admin", "house_admin", "backoffice"}:
        base += "\nУ вас расширенные права. Полный список в /help."
    await message.answer(base, reply_markup=main_reply_kb(role_for_kb))
    if is_super_admin(message.from_user.id) or role == "admin":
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
                "— Кнопка 'Отправить заявки' — переслать заявки бэкофису\n"
                "— Кнопка 'Поиск' — поиск телефона по госномеру\n"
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
            "— Кнопка 'Отправить заявки' — передать задачи бэкофису (только админ)\n"
            "— Кнопка 'Изменения внесены' — подтвердить обработку телефонов (бэкофис)\n"
            "— Кнопка 'Поиск' — телефон по госномеру (только админ)\n"
            "— /send_add_phone, /send_remove_phone — стандартные сообщения"
        )
    role_for_kb = "admin" if (is_super_admin(message.from_user.id) or me["role"] == "house_admin") else me["role"]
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
    street_key = call.data.split(":")[-1]
    if street_key == "leninskiy":
        street_name = "Ленинский проспект"
    else:
        street_name = "Малая Калужская"
    await state.update_data(street_key=street_key, street=street_name)
    await call.message.answer(f"Улица: {street_name}. Выберите дом:", reply_markup=add_house_kb(street_key))
    await call.answer()


@router.callback_query(F.data.startswith("add:house:"))
async def cb_add_house(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    street_name = data.get("street")
    if not street_name:
        await call.answer("Сначала выберите улицу", show_alert=True)
        return
    house_num = call.data.split(":")[-1]
    await state.update_data(house_number=house_num)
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
    parsed = parse_address_input(message.text or "")
    if not parsed:
        await message.answer("Введите адрес в формате 'Улица, Дом'.")
        return
    street, house_number = parsed
    await state.update_data(street=street, house_number=house_number)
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
            street=data["street"],
            house_number=data["house_number"],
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
    parsed = parse_address_input(message.text or "")
    if not parsed:
        await message.answer("Введите адрес в формате 'Улица, Дом'.")
        return
    street, house_number = parsed
    await state.update_data(street=street, house_number=house_number)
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
        street=data["street"],
        house_number=data["house_number"],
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
@router.message(F.text.in_(ADD_ENTRY_BUTTONS))
async def btn_add(message: Message, state: FSMContext):
    await cmd_add(message, state)


@router.message(F.text.in_(MY_ENTRIES_BUTTONS))
async def btn_my(message: Message):
    await cmd_my(message)


@router.message(F.text.in_(SEARCH_BUTTONS))
async def btn_search(message: Message, state: FSMContext):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    await state.clear()
    await state.set_state(PhoneLookup.plate)
    await message.answer("Введите госномер автомобиля для получения телефона водителя:")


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
    if not is_super_admin(message.from_user.id) and me["role"] == "house_admin":
        houses = await get_managed_houses(message.from_user.id)
        rows = [r for r in rows if row_house_number(r) in houses]
        if not rows:
            await message.answer("Нет записей для ваших домов.")
            return
    houses_filter = set()
    if not is_super_admin(message.from_user.id):
        if me["role"] == "house_admin":
            houses_filter = await get_managed_houses(message.from_user.id)
            rows = [r for r in rows if row_house_number(r) in houses_filter]
            if not rows:
                await message.answer("Нет записей для ваших домов.")
                return
    lines = [
        f"#{r['id']}: {r['house']} | {r['unit_type']} {r['unit']} | {r['car_make']} {r['car_model']} | {r['plate']} | {r['driver_name']} | {r['driver_phone']}"
        for r in rows
    ]
    await message.answer("\n".join(lines[:50]))


@router.message(F.text.in_(EXPORT_BUTTONS))
async def btn_export(message: Message):
    await cmd_export(message)


@router.message(F.text.in_(PENDING_BUTTONS))
async def btn_pending(message: Message):
    await cmd_pending(message)


@router.message(F.text.in_(DELETE_BUTTONS))
async def btn_delete(message: Message, state: FSMContext):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    await state.clear()
    await show_delete_options(message)


@router.message(F.text.in_(ADD_ADMIN_BUTTONS))
async def btn_add_admin(message: Message):
    if not is_super_admin(message.from_user.id):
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
    if not is_super_admin(call.from_user.id):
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
    if not is_super_admin(call.from_user.id):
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
                "— Кнопка 'Отправить заявки' — переслать задачи бэкофису\n"
                "— Кнопка 'Поиск' — поиск телефона по госномеру\n"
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
    if not is_super_admin(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    await call.answer("Отменено")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data == "phone_tasks:done")
async def cb_phone_tasks_done(call: CallbackQuery):
    me = await db.ensure_user(call.from_user.id, call.from_user.username or "", call.from_user.full_name or "")
    if me["role"] not in {"backoffice", "admin"}:
        await call.answer("Недостаточно прав.", show_alert=True)
        return
    result = await complete_dispatch_tasks()
    await call.answer("Готово" if result["ok"] else "Нет заявок")
    await call.message.answer(result["message"])


@router.message(F.text.in_(SEND_TASKS_BUTTONS))
async def btn_send_tasks(message: Message):
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    entry_tasks = await db.list_entry_tasks(status=0)
    phone_tasks = [dict(row) for row in await db.list_phone_tasks(status=0)]
    if not entry_tasks and not phone_tasks:
        await message.answer("Нет заявок для отправки.")
        return
    houses_filter: Optional[set[str]] = None
    if not is_super_admin(message.from_user.id):
        houses = await get_managed_houses(message.from_user.id)
        if not houses:
            await message.answer("Нет домов для управления.")
            return
        houses_filter = houses
        entry_tasks = [
            t
            for t in entry_tasks
            if extract_house_number_from_entry(t.get("entry_data") or {}) in houses_filter
        ]
        phone_tasks = []
        if not entry_tasks:
            await message.answer("Нет заявок для ваших домов.")
            return
    backoffice_users = await db.list_users_by_role("backoffice")
    recipients = [u["tg_id"] for u in backoffice_users if u["tg_id"]]
    if not recipients:
        await message.answer("Нет пользователей с ролью бэкофис для отправки.")
        return
    parts = []
    if entry_tasks:
        parts.append(format_entry_tasks_message(entry_tasks))
    if phone_tasks:
        parts.append(format_phone_tasks_message(phone_tasks))
    text = "\n\n".join(parts)
    sent = 0
    for tg_id in recipients:
        try:
            await message.bot.send_message(tg_id, text, reply_markup=tasks_done_kb())
            sent += 1
        except Exception:
            continue
    if not sent:
        await message.answer("Не удалось доставить сообщения бэкофису.")
        return
    await db.mark_entry_tasks_sent([t["id"] for t in entry_tasks])
    await db.mark_phone_tasks_sent([t["id"] for t in phone_tasks])
    await message.answer(
        f"Отправлено {len(entry_tasks)} авто-заявок и {len(phone_tasks)} телефонных заявок {sent} получателям."
    )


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


@router.message(F.text.in_(ADD_PHONE_BUTTONS))
async def btn_send_add_phone(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(kind="add")
    await state.set_state(SendPhone.phone)
    await message.answer("Укажите номер телефона для добавления:")


@router.message(F.text.in_(REMOVE_PHONE_BUTTONS))
async def btn_send_remove_phone(message: Message, state: FSMContext):
    await state.clear()
    await state.update_data(kind="remove")
    await state.set_state(SendPhone.phone)
    await message.answer("Укажите номер телефона для удаления:")


@router.message(F.text.in_(TASKS_DONE_BUTTONS))
async def btn_tasks_done(message: Message):
    me = await db.ensure_user(message.from_user.id, message.from_user.username or "", message.from_user.full_name or "")
    if me["role"] not in {"backoffice", "admin"}:
        await message.answer("Недостаточно прав.")
        return
    result = await complete_dispatch_tasks()
    await message.answer(result["message"])


# -----------------
# Search
# -----------------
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
    houses_filter: Optional[set[str]] = None
    if not is_super_admin(message.from_user.id):
        houses = await get_managed_houses(message.from_user.id)
        if not houses:
            await message.answer("Нет домов для управления.")
            return
        houses_filter = houses
    shown = False
    for req in items:
        ed = req["entry_data"] or {}
        if houses_filter:
            house_num = request_house_number(req)
            if not house_num or house_num not in houses_filter:
                continue
        if req["action"] in {"phone_add", "phone_remove"}:
            action_text = "Добавить телефон" if req["action"] == "phone_add" else "Удалить телефон"
            text = (
                f"Заявка #{req['id']} ({action_text}) от user_id={req['user_id']}\n"
                f"Телефон: {ed.get('phone','?')}"
            )
        else:
            text = (
                f"Заявка #{req['id']} ({req['action']}) от user_id={req['user_id']}\n"
                f"Дом: {ed.get('house','?')} | Тип: {ed.get('unit_type','?')} | Помещение: {ed.get('unit','?')}\n"
                f"Авто: {ed.get('car_make','?')} {ed.get('car_model','?')} | Номер: {ed.get('plate','?')}\n"
                f"Водитель: {ed.get('driver_name','?')} | Телефон: {ed.get('driver_phone','?')}"
            )
        await message.answer(text, reply_markup=pending_request_kb(req["id"]))
        shown = True
    if not shown:
        await message.answer("Нет заявок для ваших домов.")


@router.callback_query(F.data.startswith("apr:"))
async def cb_approve(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    req_id = int(call.data.split(":", 1)[1])
    req = await db.get_change_request(req_id)
    if not req or req.get("status") != "pending":
        await call.answer("Заявка не найдена", show_alert=True)
        return
    if not await can_manage_request(call.from_user.id, req):
        await call.answer("Недостаточно прав.", show_alert=True)
        return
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
    req = await db.get_change_request(req_id)
    if not req or req.get("status") != "pending":
        await call.answer("Заявка не найдена", show_alert=True)
        return
    if not await can_manage_request(call.from_user.id, req):
        await call.answer("Недостаточно прав.", show_alert=True)
        return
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
    houses_filter: Optional[set[str]] = None
    if me["role"] == "house_admin" and not is_super_admin(message.from_user.id):
        houses = await get_managed_houses(message.from_user.id)
        if not houses:
            await message.answer("Нет домов для экспорта.")
            return
        houses_filter = houses
    path, kind = await db.export_entries(houses_filter)
    initiator = (
        f"@{message.from_user.username}" if message.from_user.username else f"tg_id={message.from_user.id}"
    )
    caption = f"Экспорт ({kind}). Запросил: {initiator}"

    try:
        await message.answer_document(FSInputFile(path), caption=caption)
    except Exception as e:
        await message.answer(f"Не удалось отправить файл: {e}")


# -----------------
# Roles
# -----------------
@router.message(Command("set_role"))
async def cmd_set_role(message: Message):
    if not is_super_admin(message.from_user.id):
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
    if role not in {"user", "admin", "backoffice", "house_admin"}:
        await message.answer("Роль: user|admin|backoffice|house_admin")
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

    action = "phone_add" if kind == "add" else "phone_remove"
    req_id = await db.create_change_request(
        user_id=me["id"],
        action=action,
        target_entry_id=None,
        entry_data={"phone": phone, "kind": kind},
        note=None,
    )
    await message.answer(f"Заявка на {'добавление' if kind=='add' else 'удаление'} телефона отправлена админам. #{req_id}")
    for admin in load_admin_ids():
        try:
            await message.bot.send_message(
                admin,
                f"Заявка #{req_id} на {'добавление' if kind=='add' else 'удаление'} телефона: {phone}",
                reply_markup=pending_request_kb(req_id),
            )
        except Exception:
            pass


# -----------------
# Phone lookup by plate
# -----------------
@router.message(PhoneLookup.plate)
async def handle_phone_lookup(message: Message, state: FSMContext):
    if not await has_admin_power(message.from_user.id):
        await state.clear()
        await message.answer("Только для администраторов.")
        return
    plate_raw = (message.text or "").strip()
    if not plate_raw:
        await message.answer("Введите госномер или отмените действие.")
        return
    rows = await db.find_entries_by_plate(plate_raw)
    await state.clear()
    if not rows:
        await message.answer("Записи с таким госномером не найдены.")
        return
    lines = []
    for row in rows[:10]:
        car_make = row["car_make"] or ""
        car_model = row["car_model"] or ""
        car = f"{car_make} {car_model}".strip()
        car_part = car if car else "Авто не указано"
        plate = row["plate"] or "?"
        driver_name = row["driver_name"] or "Имя не указано"
        driver_phone = row["driver_phone"] or "Телефон не указан"
        lines.append(
            f"#{row['id']}: {plate} — {driver_name} | {driver_phone}\n"
            f"{row['house']} | {row['unit_type']} {row['unit']} | {car_part}"
        )
    if len(rows) > 10:
        lines.append("Показаны первые 10 записей.")
    await message.answer("\n\n".join(lines))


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
                        "— Кнопка 'Отправить заявки' — переслать задачи бэкофису\n"
                        "— Кнопка 'Поиск' — поиск телефона по госномеру\n"
                        "— /send_add_phone, /send_remove_phone — стандартные сообщения"
                    ),
                )
                await db.set_admin_notified(aid, 1)
            except Exception:
                # Ignore DM failures (user didn't start bot yet)
                pass
    house_map_raw = load_house_admins()
    houses_by_user: dict[int, set[str]] = defaultdict(set)
    for house_num, ids in house_map_raw.items():
        house_str = str(house_num).strip()
        if not house_str:
            continue
        for tid in ids:
            try:
                tid_int = int(tid)
            except ValueError:
                continue
            houses_by_user[tid_int].add(house_str)
    existing_house_admins = await db.list_users_by_role("house_admin")
    existing_ids = {row["tg_id"] for row in existing_house_admins if row["tg_id"]}
    for user_id, houses in houses_by_user.items():
        await db.ensure_user(user_id, username="", full_name="")
        await db.set_user_role(user_id, "house_admin")
        await db.set_house_admin_houses(user_id, list(houses))
    for tg_id in existing_ids - set(houses_by_user.keys()):
        await db.set_house_admin_houses(tg_id, [])
        await db.set_user_role(tg_id, "user")
    for bid in load_backoffice_ids():
        await db.ensure_user(bid, username="", full_name="")
        await db.set_user_role(bid, "backoffice")


# -----------------
# Admin delete entry
# -----------------
@router.message(Command("delete"))
async def cmd_delete(message: Message):
    # Only admins (not backoffice)
    if not await has_admin_power(message.from_user.id):
        await message.answer("Только для администраторов.")
        return
    await show_delete_options(message)


@router.callback_query(F.data.startswith("delsearch:"))
async def cb_delete_search(call: CallbackQuery, state: FSMContext):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    mode = call.data.split(":", 1)[1]
    prompts = {
        "plate": "Введите госномер для поиска:",
        "unit": "Введите номер квартиры/помещения:",
        "phone": "Введите телефон водителя:",
    }
    prompt = prompts.get(mode)
    if not prompt:
        await call.answer("Неизвестный тип поиска.", show_alert=True)
        return
    await state.update_data(delete_mode=mode)
    await state.set_state(DeleteEntry.query)
    await call.message.answer(prompt)
    await call.answer()


@router.callback_query(F.data.startswith("del:pick:"))
async def cb_delete_pick(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    try:
        entry_id = int(call.data.split(":")[2])
    except Exception:
        await call.answer("Некорректные данные", show_alert=True)
        return
    row = await db.get_entry(entry_id)
    if not row:
        await call.answer("Запись не найдена", show_alert=True)
        return
    house_number = row_house_number(row)
    if not await can_manage_house(call.from_user.id, house_number):
        await call.answer("Недостаточно прав для этого дома.", show_alert=True)
        return
    await send_delete_confirmation(call.message.answer, row)
    await call.answer()


@router.message(DeleteEntry.query)
async def handle_delete_query(message: Message, state: FSMContext):
    data = await state.get_data()
    mode = data.get("delete_mode")
    await state.clear()
    if mode not in {"plate", "unit", "phone"}:
        await message.answer("Сначала выберите тип поиска через кнопку удаления.")
        return
    query = (message.text or "").strip()
    if not query:
        await message.answer("Пустой запрос, повторите попытку.")
        return
    if mode == "plate":
        rows = await db.find_entries_by_plate(query)
    elif mode == "unit":
        rows = await db.find_entries_by_unit(query)
    else:
        rows = await db.find_entries_by_driver_phone(query)
    rows = await filter_entries_for_user(rows, message.from_user.id)
    if not rows:
        await message.answer("Записей не найдено.")
        return
    if len(rows) == 1:
        await send_delete_confirmation(message.answer, rows[0])
        return
    buttons = []
    ids = []
    for row in rows[:50]:
        ids.append(str(row["id"]))
        label = f"#{row['id']}: {row['house']} | {row['unit_type']} {row['unit']} | {row['plate']}"
        buttons.append([InlineKeyboardButton(text=label, callback_data=f"del:pick:{row['id']}")])
    if len(ids) > 1:
        batch = ",".join(ids)
        buttons.append([InlineKeyboardButton(text="Удалить все найденные", callback_data=f"delbatch:{batch}")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    await message.answer("Выберите запись для удаления или удалите все:", reply_markup=kb)


@router.callback_query(F.data.startswith("del:"))
async def cb_delete(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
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
    house_number = row_house_number(row)
    if not await can_manage_house(call.from_user.id, house_number):
        await call.answer("Недостаточно прав для этого дома.", show_alert=True)
        return
    me = await db.ensure_user(call.from_user.id, call.from_user.username or "", call.from_user.full_name or "")
    req_id = await db.create_change_request(
        user_id=me["id"],
        action="delete",
        target_entry_id=entry_id,
        entry_data=dict(row),
        note=None,
    )
    await db.approve_request(req_id, approver_tg_id=call.from_user.id)
    await call.answer("Отправлено в очередь")
    try:
        await call.message.edit_text(
            f"Заявка на удаление записи #{entry_id} добавлена в очередь. Отправьте бэкофису через кнопку 'Отправить заявки'."
        )
    except Exception:
        await call.message.edit_reply_markup(reply_markup=None)


@router.callback_query(F.data.startswith("delbatch:"))
async def cb_delete_batch_prompt(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    payload = call.data.split(":", 1)[1]
    ids = [s for s in payload.split(",") if s.strip()]
    if not ids:
        await call.answer("Пустой список")
        return
    await call.message.answer(
        f"Удалить все найденные записи ({len(ids)})?",
        reply_markup=confirm_delete_all_kb(",".join(ids)),
    )
    await call.answer()


@router.callback_query(F.data.startswith("delall:"))
async def cb_delete_all(call: CallbackQuery):
    if not await has_admin_power(call.from_user.id):
        await call.answer("Только админ.", show_alert=True)
        return
    _, choice, payload = call.data.split(":", 2)
    ids = [int(s) for s in payload.split(",") if s.strip().isdigit()]
    if not ids:
        await call.answer("Нет записей")
        return
    if choice == "no":
        await call.answer("Отменено")
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    me = await db.ensure_user(call.from_user.id, call.from_user.username or "", call.from_user.full_name or "")
    success = 0
    for entry_id in ids:
        row = await db.get_entry(entry_id)
        if not row:
            continue
        house_number = row_house_number(row)
        if not await can_manage_house(call.from_user.id, house_number):
            continue
        req_id = await db.create_change_request(
            user_id=me["id"],
            action="delete",
            target_entry_id=entry_id,
            entry_data=dict(row),
            note=None,
        )
        await db.approve_request(req_id, approver_tg_id=call.from_user.id)
        success += 1
    await call.answer("Готово" if success else "Не удалось")
    try:
        await call.message.edit_text(
            f"В очередь добавлено {success} заявок на удаление. Отправьте бэкофису через кнопку 'Отправить заявки'."
        )
    except Exception:
        pass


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
