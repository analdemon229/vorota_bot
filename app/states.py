from aiogram.fsm.state import StatesGroup, State


class AddEntry(StatesGroup):
    house = State()
    unit_type = State()
    unit = State()
    car_make = State()
    car_model = State()
    plate = State()
    driver_name = State()
    driver_phone = State()


class EditEntry(StatesGroup):
    entry_id = State()
    house = State()
    unit_type = State()
    unit = State()
    car_make = State()
    car_model = State()
    plate = State()
    driver_name = State()
    driver_phone = State()


class SendPhone(StatesGroup):
    phone = State()


class SearchState(StatesGroup):
    query = State()


class PhoneLookup(StatesGroup):
    plate = State()


class DeleteEntry(StatesGroup):
    query = State()
