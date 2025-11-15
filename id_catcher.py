import asyncio
import logging

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import Message

from app.config import load_bot_token


router = Router()


@router.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        "ID-catcher запущен. Пришлите любое сообщение — выведу ваш tg_id в консоль."
    )


@router.message()
async def any_message(message: Message):
    uid = message.from_user.id
    uname = message.from_user.username
    name = message.from_user.full_name
    print(f"[ID-CATCHER] tg_id={uid} username=@{uname} name={name}")
    await message.answer(f"Ваш tg_id: {uid}. Смотри консоль для подробностей.")


async def main():
    logging.basicConfig(level=logging.INFO)
    token = load_bot_token()
    if not token:
        raise RuntimeError("Укажите токен бота в config/bot_token.txt")
    bot = Bot(token=token)
    dp = Dispatcher()
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

