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
    rows: list[list[KeyboardButton]] = []
    # Common
    rows.append([KeyboardButton(text="➕ Добавить запись"), KeyboardButton(text="🧾 Мои записи")])
    # Standard messages for everyone
    rows.append([
        KeyboardButton(text="➕ Телефон в базы ворот"),
        KeyboardButton(text="➖ Телефон из баз ворот"),
    ])
    # Edit is common (asks for id and goes through approval flow)
    rows.append([KeyboardButton(text="✏️ Изменить запись")])
    # Staff-specific
    if role in {"backoffice", "admin"}:
        rows.append([KeyboardButton(text="🔎 Поиск"), KeyboardButton(text="📤 Экспорт")])
    if role == "admin":
        rows.append([KeyboardButton(text="🧺 Заявки"), KeyboardButton(text="🗑 Удалить запись")])
        rows.append([KeyboardButton(text="👑 Добавить админа")])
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
