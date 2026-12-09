from aiogram.fsm.state import State, StatesGroup


class M1Edit(StatesGroup):
    price = State()
    faq_answer = State()
    faq_new_q = State()
    faq_new_a = State()
    hours = State()
    human = State()


class Checkout(StatesGroup):
    name = State()
    phone = State()
    address = State()
    confirm = State()


class Relay(StatesGroup):
    customer = State()
    agent = State()


class AIChat(StatesGroup):
    active = State()


class Quote(StatesGroup):
    business = State()
    wish = State()


class Announce(StatesGroup):
    text = State()
