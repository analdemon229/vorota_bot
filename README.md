Ворота-бот (aiogram + SQLite)

Запускает Telegram-бот для работы с базой автомобилей/водителей. Данные хранятся в SQLite. Экспорт — XLSX (при наличии openpyxl) или CSV.

Быстрый старт
- Python 3.10+
- Установите зависимости: `pip install -r requirements.txt` (опционально `openpyxl`)
- Укажите токен в `config/bot_token.txt`
- Добавьте id админов построчно в `config/admin_ids.txt` (или получите их через `id_catcher.py`)
- Запуск основного бота: `python bot.py`
- Запуск ловца ID: `python id_catcher.py`

Роли
- user — подаёт заявки, видит свои записи
- admin — утверждает заявки, назначает роли, экспорт
- backoffice — прямое взаимодействие с обслуживающей компанией, экспорт

Основные команды
- /start, /help
- /add — заявка на добавление записи (админ утверждает)
- /my — показать свои записи
- /search <текст> — поиск по базе (admin/backoffice)
- /pending — заявки на утверждение (admin)
- /export — выгрузка базы (admin/backoffice)
- /set_role <tg_id> <user|admin|backoffice> — назначить роль (admin)
- /set_service_chat — выполните в чате обслуживающей компании
- /send_add_phone, /send_remove_phone — стандартные сообщения (user → заявка, admin/backoffice → отправка)

Структура БД (SQLite)
- users(id, tg_id, username, full_name, role, phone, created_at)
- entries(id, house, unit_type, unit, car_make, car_model, plate, driver_name, driver_phone, created_by, updated_at)
- change_requests(id, user_id, action, target_entry_id, entry_data, status, created_at, resolved_at, approved_by, note)
- settings(key, value) — хранит service_chat_id
- audit_log — зарезервировано под аудит

Конфигурация
- `config/bot_token.txt` — токен бота
- `config/admin_ids.txt` — список tg_id админов (по одному в строке)
- Переменные окружения (опционально): `BOT_TOKEN`, `ADMIN_IDS`, `DB_PATH`

Экспорт
- Если установлен `openpyxl`, формируется `tmp/export.xlsx`
- Иначе — `tmp/export.csv`

