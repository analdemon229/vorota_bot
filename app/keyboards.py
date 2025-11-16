from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
)


def add_street_kb() -> InlineKeyboardMarkup:
    # Ленинский — первым
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Ленинский проспект", callback_data="add:street:leninskiy")],
            [InlineKeyboardButton(text="Малая Калужская", callback_data="add:street:malaya")],
        ]
    )


def add_house_kb(street_key: str) -> InlineKeyboardMarkup:
    if street_key == "leninskiy":
        houses = [21, 23, 25]
    else:
        houses = [8, 12]
    row = [InlineKeyboardButton(text=str(h), callback_data=f"add:house:{h}") for h in houses]
    return InlineKeyboardMarkup(inline_keyboard=[row])


def unit_type_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Квартира", callback_data="add:unit_type:квартира"),
                InlineKeyboardButton(text="Нежилое", callback_data="add:unit_type:нежилое"),
            ]
        ]
    )


def yes_no_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да", callback_data="yes"), InlineKeyboardButton(text="Нет", callback_data="no")]
        ]
    )


def pending_request_kb(req_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Утвердить", callback_data=f"apr:{req_id}"),
                InlineKeyboardButton(text="Отклонить", callback_data=f"rej:{req_id}"),
            ]
        ]
    )


def confirm_delete_kb(entry_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да, удалить", callback_data=f"del:yes:{entry_id}"),
                InlineKeyboardButton(text="Отмена", callback_data=f"del:no:{entry_id}"),
            ]
        ]
    )


def main_reply_kb(role: str) -> ReplyKeyboardMarkup:
    # role is one of: 'user', 'backoffice', 'admin'
    is_admin = role in {"admin", "house_admin"}
    rows: list[list[KeyboardButton]] = []

    add_text = "Добавить запись" if is_admin else "➕ Добавить запись"
    my_text = "Мои записи" if is_admin else "🧾 Мои записи"
    add_phone_text = "Добавить телефон в базу" if is_admin else "➕ Добавить телефон в базу"
    remove_phone_text = "Удалить телефон из базы" if is_admin else "➖ Удалить телефон из базы"
    search_text = "Поиск" if is_admin else "🔎 Поиск"
    export_text = "Экспорт" if is_admin else "📤 Экспорт"
    pending_text = "Заявки" if is_admin else "🧺 Заявки"
    delete_text = "Удалить запись" if is_admin else "🗑 Удалить запись"
    add_admin_text = "Добавить админа" if is_admin else "👑 Добавить админа"

    # Common
    rows.append([KeyboardButton(text=add_text), KeyboardButton(text=my_text)])
    # Standard messages (admins используют команды)
    if not is_admin:
        rows.append([
            KeyboardButton(text=add_phone_text),
            KeyboardButton(text=remove_phone_text),
        ])
    # Staff-specific
    if role == "backoffice":
        rows.append([KeyboardButton(text=export_text)])
        rows.append([KeyboardButton(text="Изменения внесены")])
    if is_admin:
        rows.append([KeyboardButton(text=search_text), KeyboardButton(text=export_text)])
        rows.append([KeyboardButton(text=pending_text), KeyboardButton(text=delete_text)])
        rows.append([KeyboardButton(text="Отправить заявки"), KeyboardButton(text=add_admin_text)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=False)


def confirm_promote_kb(tg_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да", callback_data=f"promote:yes:{tg_id}"),
                InlineKeyboardButton(text="Нет", callback_data=f"promote:no:{tg_id}"),
            ]
        ]
    )


def delete_search_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="По номеру авто", callback_data="delsearch:plate")],
            [InlineKeyboardButton(text="По квартире", callback_data="delsearch:unit")],
            [InlineKeyboardButton(text="По телефону", callback_data="delsearch:phone")],
        ]
    )


def confirm_delete_all_kb(batch: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да, удалить все", callback_data=f"delall:yes:{batch}"),
                InlineKeyboardButton(text="Отмена", callback_data=f"delall:no:{batch}"),
            ]
        ]
    )


def tasks_done_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Изменения внесены", callback_data="phone_tasks:done")]
        ]
    )
