import asyncio
import html
import logging
import os
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import LinkPreviewOptions, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from aiogram.utils.keyboard import InlineKeyboardBuilder

from parser import search_novus
from atb_parser import ATBParser
from silpo_parser import SilpoParser, DEFAULT_SILPO_BRANCH
from fora_parser import ForaParser, DEFAULT_FORA_FILIAL
from locations import find_stores_by_street, find_nearest_stores, find_nearest_list, ALL_STORES, POPULAR_ZONES
from smart_search import interpret_query, filter_and_rank, format_ai_hint

load_dotenv()

logging.basicConfig(level=logging.INFO)
bot = Bot(token=os.getenv("BOT_TOKEN"))
# TODO: Replace MemoryStorage with RedisStorage for production
dp = Dispatcher(storage=MemoryStorage())

atb_parser = ATBParser()
silpo_parser = SilpoParser()
fora_parser = ForaParser()


# --- СТАНИ FSM ---
class SearchFlow(StatesGroup):
    choosing_action = State()
    waiting_for_street = State()
    choosing_store_from_list = State()
    waiting_for_product = State()
    viewing_results = State()


# --- КЛАВІАТУРИ ---
def get_main_menu_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="⚖️ Порівняти ціни (Всі 4 мережі)", callback_data="act_compare")
    builder.button(text="🟢 Novus", callback_data="act_novus")
    builder.button(text="🔵 АТБ", callback_data="act_atb")
    builder.button(text="🟠 Сільпо", callback_data="act_silpo")
    builder.button(text="🔴 Фора", callback_data="act_fora")
    builder.adjust(1, 2, 2)
    return builder.as_markup()


def get_zones_kb(mode: str = "compare"):
    builder = InlineKeyboardBuilder()
    for idx, zone in enumerate(POPULAR_ZONES):
        builder.button(
            text=zone["title"],
            callback_data=f"pick_quick_zone:{idx}",
        )
    builder.adjust(2)
    builder.row(
        types.InlineKeyboardButton(
            text="📍 Знайти найближчі (моя геолокація)",
            callback_data="act_ask_geo",
        )
    )
    builder.row(
        types.InlineKeyboardButton(
            text="✍️ Ввести іншу вулицю / район вручну",
            callback_data="act_manual_street",
        )
    )
    builder.row(
        types.InlineKeyboardButton(
            text="🔙 Назад до вибору мережі",
            callback_data="act_restart",
        )
    )
    return builder.as_markup()


def get_results_kb(has_more: bool = False):
    builder = InlineKeyboardBuilder()
    if has_more:
        builder.button(text="➕ Показати ще", callback_data="act_load_more")
    builder.button(text="🔎 Інший товар тут", callback_data="act_another_product")
    builder.button(text="📍 Змінити магазин / адресу", callback_data="act_restart")
    builder.adjust(1)
    return builder.as_markup()


def format_product_batch(
    novus_list: list,
    atb_list: list,
    silpo_list: list,
    fora_list: list,
    offset: int,
    limit: int = 4,
):
    lines = []

    def append_store_block(header_title: str, items: list, name_key: str = "name", price_key: str = "price"):
        batch = items[offset:offset + limit]
        if not batch:
            return
        lines.append(header_title)
        for idx, item in enumerate(batch, start=offset + 1):
            if not isinstance(item, dict):
                continue
            price = f"{item.get(price_key, 0):.2f} грн"
            old_price = item.get("old_price")
            if old_price:
                price_str = f"<b>{price}</b> <s>(було {float(old_price):.2f} грн)</s>"
            else:
                price_str = f"<b>{price}</b>"
            stock = "🟢" if item.get("in_stock", True) else "🟡"
            raw_title = str(item.get(name_key, "Товар")).strip()
            title = html.escape(raw_title)
            url = item.get("url")
            link = f'<a href="{url}">{title}</a>' if url else title
            lines.append(f"{idx}. {link}\n   💰 {price_str} {stock}")
        lines.append("")

    append_store_block("🟢 <b>NOVUS:</b>", novus_list, name_key="title", price_key="min_price")
    append_store_block("🔵 <b>АТБ:</b>", atb_list, name_key="name", price_key="price")
    append_store_block("🟠 <b>СІЛЬПО:</b>", silpo_list, name_key="name", price_key="price")
    append_store_block("🔴 <b>ФОРА:</b>", fora_list, name_key="name", price_key="price")

    return "\n".join(lines).strip()


# --- ГОЛОВНЕ МЕНЮ ТА НАВІГАЦІЯ ---
@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await state.set_state(SearchFlow.choosing_action)
    await message.answer(
        "👋 <b>Вітаю в помічнику цін супермаркетів Києва!</b>\n\nОберіть мережу або режим порівняння:",
        reply_markup=get_main_menu_kb(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "act_restart")
async def cb_restart(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(SearchFlow.choosing_action)
    await callback.message.edit_text(
        "👋 <b>Оберіть мережу або режим порівняння:</b>",
        reply_markup=get_main_menu_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data == "act_another_product")
async def cb_another_product(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    search_type = data.get("search_type", "single")
    location_label = data.get("zone_title") if search_type == "compare" else data.get("store_name", "Обраний магазин")

    await state.set_state(SearchFlow.waiting_for_product)
    await callback.message.answer(
        f"🏬 <b>Локація:</b> {html.escape(location_label)}\n"
        f"✍️ Напишіть назву наступного товару:",
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data.in_(["act_compare", "act_novus", "act_atb", "act_silpo", "act_fora"]))
async def cb_action_chosen(callback: types.CallbackQuery, state: FSMContext):
    mode = callback.data.replace("act_", "")
    await state.update_data(mode=mode)
    await state.set_state(SearchFlow.waiting_for_street)

    mode_titles = {
        "compare": "⚖️ Порівняння цін (Всі 4 мережі)",
        "novus": "🟢 Novus",
        "atb": "🔵 АТБ",
        "silpo": "🟠 Сільпо",
        "fora": "🔴 Фора",
    }
    title = mode_titles.get(mode, "Пошук")

    await callback.message.edit_text(
        f"📍 <b>Режим:</b> {title}\n\n"
        f"Оберіть ваш район або метро кнопкою нижче,\n"
        f"або надішліть назву вулиці повідомленням у чат:",
        reply_markup=get_zones_kb(mode),
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("pick_quick_zone:"))
async def cb_pick_quick_zone(callback: types.CallbackQuery, state: FSMContext):
    idx = int(callback.data.split(":")[1])
    zone = POPULAR_ZONES[idx]
    street_query = zone["query"]
    zone_title = zone["title"]

    data = await state.get_data()
    mode = data.get("mode", "compare")

    stores = find_stores_by_street(street_query)

    if mode in ("novus", "atb", "silpo", "fora"):
        matching = [s for s in stores if s["market"] == mode]
        store = matching[0] if matching else None
        store_id = store["id"] if store else "all"
        store_name = store["name"] if store else f"{mode.upper()} ({zone_title})"

        await state.update_data(
            selected_market=mode,
            store_id=store_id,
            store_name=store_name,
            search_type="single",
        )
        await state.set_state(SearchFlow.waiting_for_product)
        await callback.message.edit_text(
            f"✅ <b>Обрано:</b> {html.escape(store_name)}\n\n"
            f"✍️ Напишіть назву товару (наприклад: <code>молоко</code>, <code>квас</code>, <code>чіпси</code>):",
            parse_mode="HTML",
        )
    else:
        # compare mode
        atb_id = "1154"
        novus_id = "all"
        silpo_id = DEFAULT_SILPO_BRANCH
        fora_id = DEFAULT_FORA_FILIAL

        for s in stores:
            if s["market"] == "atb" and atb_id == "1154":
                atb_id = str(s["id"])
            elif s["market"] == "novus" and novus_id == "all":
                novus_id = str(s["id"])
            elif s["market"] == "silpo" and silpo_id == DEFAULT_SILPO_BRANCH:
                silpo_id = str(s["id"])
            elif s["market"] == "fora" and fora_id == DEFAULT_FORA_FILIAL:
                fora_id = str(s["id"])

        await state.update_data(
            novus_store_id=novus_id,
            atb_store_id=atb_id,
            silpo_store_id=silpo_id,
            fora_store_id=fora_id,
            zone_title=zone_title,
            search_type="compare",
        )
        await state.set_state(SearchFlow.waiting_for_product)
        await callback.message.edit_text(
            f"⚖️ <b>Зону обрано:</b> {html.escape(zone_title)} (Novus, АТБ, Сільпо, Фора)\n\n"
            f"✍️ Напишіть назву товару для порівняння цін:",
            parse_mode="HTML",
        )
    await callback.answer()


@dp.callback_query(F.data == "act_manual_street")
async def cb_manual_street(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(SearchFlow.waiting_for_street)
    builder = InlineKeyboardBuilder()
    builder.button(text="🔙 До вибору районів", callback_data="act_back_to_zones")
    await callback.message.edit_text(
        "✍️ <b>Введіть назву вулиці, району або орієнтир:</b>\n\n"
        "<i>Наприклад: Берестейський, Бажана, Гаврилишина, КПІ, Гавела, Курбаса, Оболонь...</i>",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data == "act_back_to_zones")
async def cb_back_to_zones(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    mode = data.get("mode", "compare")
    await state.set_state(SearchFlow.waiting_for_street)
    await callback.message.edit_text(
        "📍 <b>Оберіть ваш район або метро зі списку:</b>\n"
        "або надішліть назву вулиці повідомленням у чат:",
        reply_markup=get_zones_kb(mode),
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data == "act_ask_geo")
async def cb_ask_geo(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(SearchFlow.waiting_for_street)
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📍 Надіслати мою геолокацію", request_location=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await callback.message.answer(
        "📍 Натисніть кнопку <b>«Надіслати мою геолокацію»</b> нижче або прикріпіть локацію через 📎 у Telegram:",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await callback.answer()


@dp.message(SearchFlow.waiting_for_street, F.location)
async def handle_location_input(message: types.Message, state: FSMContext):
    lat = message.location.latitude
    lon = message.location.longitude
    data = await state.get_data()
    mode = data.get("mode", "compare")

    if mode in ("novus", "atb", "silpo", "fora"):
        nearest = find_nearest_list(lat, lon, market=mode, limit=1)
        if not nearest:
            await message.answer("❌ Поблизу магазинів цієї мережі не знайдено.", reply_markup=ReplyKeyboardRemove())
            return
        st = nearest[0]
        dist = f"{int(st['distance_km'] * 1000)} м" if st["distance_km"] < 1 else f"{st['distance_km']:.1f} км"
        store_label = f"{st['name']} ({dist})"
        await state.update_data(
            selected_market=mode,
            store_id=st["id"],
            store_name=store_label,
            search_type="single",
        )
        await state.set_state(SearchFlow.waiting_for_product)
        await message.answer(
            f"✅ <b>Найближчий магазин:</b> {html.escape(store_label)}\n\n"
            f"✍️ Напишіть назву товару (наприклад: <code>морозиво</code>, <code>молоко</code>):",
            reply_markup=ReplyKeyboardRemove(),
            parse_mode="HTML",
        )
        return

    nearest_map = find_nearest_stores(lat, lon)
    atb_s = nearest_map.get("atb")
    novus_s = nearest_map.get("novus")
    silpo_s = nearest_map.get("silpo")
    fora_s = nearest_map.get("fora")

    lines = ["📍 <b>Найближчі магазини за вашою геолокацією:</b>"]
    icons = {"novus": "🟢", "atb": "🔵", "silpo": "🟠", "fora": "🔴"}
    for m in ("novus", "atb", "silpo", "fora"):
        st = nearest_map.get(m)
        if st:
            dist = f"{int(st['distance_km'] * 1000)} м" if st["distance_km"] < 1 else f"{st['distance_km']:.1f} км"
            lines.append(f"{icons[m]} {html.escape(st['name'])} — <b>{dist}</b>")

    await state.update_data(
        novus_store_id=novus_s["id"] if novus_s else "all",
        atb_store_id=atb_s["id"] if atb_s else "1154",
        silpo_store_id=silpo_s["id"] if silpo_s else DEFAULT_SILPO_BRANCH,
        fora_store_id=fora_s["id"] if fora_s else str(DEFAULT_FORA_FILIAL),
        zone_title="Поруч зі мною (геолокація)",
        search_type="compare",
    )
    await state.set_state(SearchFlow.waiting_for_product)
    await message.answer(
        "\n".join(lines) + "\n\n✍️ Напишіть назву товару для порівняння цін:",
        reply_markup=ReplyKeyboardRemove(),
        parse_mode="HTML",
    )


@dp.message(SearchFlow.waiting_for_street, F.text)
async def handle_street_input(message: types.Message, state: FSMContext):
    street = message.text.strip()
    data = await state.get_data()
    mode = data.get("mode", "compare")

    stores = find_stores_by_street(street)

    if mode in ("novus", "atb", "silpo", "fora"):
        stores = [s for s in stores if s["market"] == mode]

    if not stores:
        await message.answer(
            f"❌ За запитом «{html.escape(street)}» магазинів не знайдено.\n"
            f"Спробуйте ввести іншу назву або оберіть район зі списку:",
            reply_markup=get_zones_kb(mode),
            parse_mode="HTML",
        )
        return

    icons = {"novus": "🟢", "atb": "🔵", "silpo": "🟠", "fora": "🔴"}
    builder = InlineKeyboardBuilder()
    for s in stores[:10]:
        prefix = icons.get(s["market"], "🏬")
        builder.button(
            text=f"{prefix} {s['name']}",
            callback_data=f"pick_store:{s['market']}:{s['id']}",
        )

    if mode == "compare":
        builder.button(
            text="⚖️ Порівняти по цьому району (всі 4 мережі)",
            callback_data=f"pick_compare_zone:{street[:30]}",
        )

    builder.button(text="📍 Меню районів", callback_data="act_back_to_zones")
    builder.button(text="🔄 Інша вулиця", callback_data="act_manual_street")
    builder.adjust(1)

    await state.set_state(SearchFlow.choosing_store_from_list)
    await message.answer(
        f"🏬 <b>Знайдено адреси поблизу «{html.escape(street)}»:</b>\n"
        f"Оберіть потрібний магазин або порівняння по району:",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pick_store:"))
async def cb_pick_store(callback: types.CallbackQuery, state: FSMContext):
    _, market, store_id = callback.data.split(":", 2)

    store_name = f"{market.upper()} (Обрана точка)"
    for s in ALL_STORES:
        if str(s["id"]) == str(store_id) and s["market"] == market:
            store_name = s["name"]
            break

    await state.update_data(
        selected_market=market,
        store_id=store_id,
        store_name=store_name,
        search_type="single",
    )

    await state.set_state(SearchFlow.waiting_for_product)
    await callback.message.edit_text(
        f"✅ <b>Обрано:</b> {html.escape(store_name)}\n\n"
        f"✍️ Напишіть назву товару (наприклад: <code>молоко</code>, <code>квас</code>, <code>чіпси</code>):",
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("pick_compare_zone:"))
async def cb_pick_compare_zone(callback: types.CallbackQuery, state: FSMContext):
    street = callback.data.split(":", 1)[1]
    stores = find_stores_by_street(street)

    atb_id = "1154"
    novus_id = "all"
    silpo_id = DEFAULT_SILPO_BRANCH
    fora_id = DEFAULT_FORA_FILIAL

    for s in stores:
        if s["market"] == "atb" and atb_id == "1154":
            atb_id = str(s["id"])
        elif s["market"] == "novus" and novus_id == "all":
            novus_id = str(s["id"])
        elif s["market"] == "silpo" and silpo_id == DEFAULT_SILPO_BRANCH:
            silpo_id = str(s["id"])
        elif s["market"] == "fora" and fora_id == DEFAULT_FORA_FILIAL:
            fora_id = str(s["id"])

    await state.update_data(
        novus_store_id=novus_id,
        atb_store_id=atb_id,
        silpo_store_id=silpo_id,
        fora_store_id=fora_id,
        zone_title=street,
        search_type="compare",
    )

    await state.set_state(SearchFlow.waiting_for_product)
    await callback.message.edit_text(
        f"⚖️ <b>Зону обрано:</b> «{html.escape(street)}» (Novus, АТБ, Сільпо, Фора)\n\n"
        f"✍️ Напишіть назву товару для порівняння цін:",
        parse_mode="HTML",
    )
    await callback.answer()


# --- ПОШУК ТОВАРІВ ---
async def _smart_market_search(market: str, plan: dict, store_id: str, limit: int) -> list:
    queries = (plan.get("queries") or [plan["corrected"]])[:3]

    async def fetch_one(q: str) -> list:
        if market == "novus":
            res = await search_novus(q, store_id=store_id, limit=limit)
            return res.get("products", []) if isinstance(res, dict) else []
        if market == "atb":
            return await atb_parser.search(q, store_id=store_id, limit=limit)
        if market == "silpo":
            return await silpo_parser.search(q, branch_id=store_id, limit=limit)
        return await fora_parser.search(q, filial_id=store_id, limit=limit)

    batches = await asyncio.gather(*[fetch_one(q) for q in queries], return_exceptions=True)
    name_key = "title" if market == "novus" else "name"
    price_key = "min_price" if market == "novus" else "price"

    merged, seen = [], set()
    for b in batches:
        if not isinstance(b, list):
            continue
        for it in b:
            if not isinstance(it, dict):
                continue
            raw_url = str(it.get("url") or "")
            base_url = raw_url.split("?", 1)[0] if raw_url else ""
            key = base_url or str(it.get(name_key, "")).lower()
            if key not in seen:
                seen.add(key)
                merged.append(it)

    return filter_and_rank(merged, plan, name_key=name_key, price_key=price_key)[:limit]


@dp.message(SearchFlow.waiting_for_product, F.text)
@dp.message(SearchFlow.viewing_results, F.text)
async def handle_product_search(message: types.Message, state: FSMContext):
    query = message.text.strip()
    if not query:
        return

    data = await state.get_data()
    search_type = data.get("search_type", "single")

    status_msg = await message.answer(f"🔎 Шукаю «{html.escape(query)}»...")
    plan = await interpret_query(query)
    hint = format_ai_hint(plan)
    hint_line = f"{html.escape(hint)}\n" if hint else ""

    novus_products, atb_products, silpo_products, fora_products = [], [], [], []
    batch_limit = 3 if search_type == "compare" else 5

    if search_type == "compare":
        zone_title = data.get("zone_title", "Обрана зона")
        atb_id = data.get("atb_store_id", "1154")
        novus_id = data.get("novus_store_id", "all")
        silpo_id = data.get("silpo_store_id", DEFAULT_SILPO_BRANCH)
        fora_id = data.get("fora_store_id", DEFAULT_FORA_FILIAL)

        novus_res, atb_res, silpo_res, fora_res = await asyncio.gather(
            _smart_market_search("novus", plan, novus_id, 30),
            _smart_market_search("atb", plan, atb_id, 30),
            _smart_market_search("silpo", plan, silpo_id, 30),
            _smart_market_search("fora", plan, fora_id, 30),
            return_exceptions=True,
        )

        if isinstance(novus_res, list):
            novus_products = novus_res
        if isinstance(atb_res, list):
            atb_products = atb_res
        if isinstance(silpo_res, list):
            silpo_products = silpo_res
        if isinstance(fora_res, list):
            fora_products = fora_res

        header = (
            f"📊 <b>Порівняння цін для «{html.escape(plan['corrected'])}»</b>\n"
            f"{hint_line}"
            f"📍 Локація: <i>{html.escape(zone_title)}</i>\n────────────────────\n"
        )
    else:
        market = data.get("selected_market")
        store_id = data.get("store_id")
        store_name = data.get("store_name", "Магазин")

        res = await _smart_market_search(market, plan, str(store_id), 45)
        if market == "novus":
            novus_products = res
        elif market == "atb":
            atb_products = res
        elif market == "silpo":
            silpo_products = res
        elif market == "fora":
            fora_products = res

        header = (
            f"🛒 <b>Результати для «{html.escape(plan['corrected'])}»</b>\n"
            f"{hint_line}"
            f"🏬 Точка: <i>{html.escape(store_name)}</i>\n────────────────────\n"
        )

    if not any([novus_products, atb_products, silpo_products, fora_products]):
        await status_msg.edit_text(
            f"❌ Товар «{html.escape(query)}» не знайдено в цій точці.\n"
            f"Напишіть інший товар або змініть магазин:",
            reply_markup=get_results_kb(has_more=False),
        )
        return

    first_batch_text = format_product_batch(
        novus_products,
        atb_products,
        silpo_products,
        fora_products,
        offset=0,
        limit=batch_limit,
    )
    full_text = header + first_batch_text

    has_more = any(
        len(lst) > batch_limit
        for lst in (novus_products, atb_products, silpo_products, fora_products)
    )

    await state.update_data(
        novus_products=novus_products,
        atb_products=atb_products,
        silpo_products=silpo_products,
        fora_products=fora_products,
        displayed_text=full_text,
        current_offset=batch_limit,
        batch_limit=batch_limit,
    )
    await state.set_state(SearchFlow.viewing_results)

    await status_msg.edit_text(
        full_text,
        parse_mode="HTML",
        link_preview_options=LinkPreviewOptions(is_disabled=True),
        reply_markup=get_results_kb(has_more=has_more),
    )


# --- КНОПКА «ПОКАЗАТИ ЩЕ» ---
@dp.callback_query(SearchFlow.viewing_results, F.data == "act_load_more")
async def cb_load_more(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    novus_products = data.get("novus_products", [])
    atb_products = data.get("atb_products", [])
    silpo_products = data.get("silpo_products", [])
    fora_products = data.get("fora_products", [])
    current_offset = data.get("current_offset", 5)
    batch_limit = data.get("batch_limit", 5)
    displayed_text = data.get("displayed_text", "")

    next_batch_text = format_product_batch(
        novus_products,
        atb_products,
        silpo_products,
        fora_products,
        offset=current_offset,
        limit=batch_limit,
    )

    new_offset = current_offset + batch_limit
    has_more = any(
        len(lst) > new_offset
        for lst in (novus_products, atb_products, silpo_products, fora_products)
    )
    updated_text = displayed_text + "\n\n" + next_batch_text

    if len(updated_text) > 3950:
        updated_text = next_batch_text

    await state.update_data(
        displayed_text=updated_text,
        current_offset=new_offset,
    )

    await callback.message.edit_text(
        updated_text,
        parse_mode="HTML",
        link_preview_options=LinkPreviewOptions(is_disabled=True),
        reply_markup=get_results_kb(has_more=has_more),
    )
    await callback.answer()


async def main():
    print("🚀 Бот запущений (Novus + АТБ + Сільпо + Фора)! Логи нижче:")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
