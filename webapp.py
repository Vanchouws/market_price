"""Вебзастосунок MarketPrice Kyiv (aiohttp).

Використовує ті самі парсери, що й Telegram-бот.
Запуск:  py webapp.py   ->  http://localhost:8080
"""
import asyncio
import logging
import os
import time
from pathlib import Path

from aiohttp import web
from dotenv import load_dotenv

from parser import search_novus
from atb_parser import ATBParser
from silpo_parser import SilpoParser, DEFAULT_SILPO_BRANCH
from fora_parser import ForaParser, DEFAULT_FORA_FILIAL
from locations import find_stores_by_street, find_nearest_stores, POPULAR_ZONES
from matching import group_products, extract_size_info, collect_size_facets
from smart_search import interpret_query, filter_and_rank, format_ai_hint

load_dotenv()
logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static" if (BASE_DIR / "static").is_dir() else BASE_DIR
_ALLOWED_STATIC = {"style.css", "app.js", "icon-192.png", "icon-512.png", "manifest.webmanifest", "sw.js"}

MARKETS = ("novus", "atb", "silpo", "fora")
MARKET_TITLES = {"novus": "Novus", "atb": "АТБ", "silpo": "Сільпо", "fora": "Фора"}
PER_MARKET_LIMIT = 45

atb_parser = ATBParser()
silpo_parser = SilpoParser()
fora_parser = ForaParser()


def resolve_stores(location_query: str) -> dict:
    """Повертає по одному магазину для кожної мережі за запитом локації."""
    defaults = {
        "novus": {"id": "all", "name": "Novus (Київ)"},
        "atb": {"id": "1154", "name": "АТБ (Київ)"},
        "silpo": {"id": DEFAULT_SILPO_BRANCH, "name": "Сільпо (Київ)"},
        "fora": {"id": str(DEFAULT_FORA_FILIAL), "name": "Фора (Київ)"},
    }
    chosen = {}
    if location_query:
        for s in find_stores_by_street(location_query):
            chosen.setdefault(s["market"], {"id": str(s["id"]), "name": s["name"]})
    return {m: chosen.get(m, defaults[m]) for m in MARKETS}


def _norm(items: list, name_key: str, price_key: str) -> list:
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get(name_key) or "Товар")
        raw_size = it.get("size") or ""
        size_key, size_label, _ = extract_size_info(name, raw_size)
        out.append({
            "name": name,
            "price": float(it.get(price_key) or 0),
            "old_price": it.get("old_price"),
            "in_stock": bool(it.get("in_stock", True)),
            "url": it.get("url") or "",
            "image": str(it.get("image") or ""),
            "size": raw_size or size_label,
            "size_key": size_key,
            "size_label": size_label,
        })
    return out


async def _run(market: str, query: str, store_id: str) -> list:
    if market == "novus":
        res = await search_novus(query, store_id=store_id, limit=PER_MARKET_LIMIT)
        return _norm(res.get("products", []), "title", "min_price")
    if market == "atb":
        res = await atb_parser.search(query, store_id=store_id, limit=PER_MARKET_LIMIT)
    elif market == "silpo":
        res = await silpo_parser.search(query, branch_id=store_id, limit=PER_MARKET_LIMIT)
    else:
        res = await fora_parser.search(query, filial_id=store_id, limit=PER_MARKET_LIMIT)
    return _norm(res, "name", "price")


async def _run_smart(market: str, plan: dict, store_id: str) -> list:
    queries = (plan.get("queries") or [plan["corrected"]])[:3]
    batches = await asyncio.gather(*[_run(market, q, store_id) for q in queries], return_exceptions=True)
    merged, seen = [], set()
    for b in batches:
        if not isinstance(b, list):
            continue
        for it in b:
            base_url = it["url"].split("?", 1)[0] if it["url"] else ""
            key = base_url or it["name"].lower()
            if key not in seen:
                seen.add(key)
                merged.append(it)
    return filter_and_rank(merged, plan, name_key="name", price_key="price")[:PER_MARKET_LIMIT]


# --- HTTP-хендлери ---
async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def api_zones(request: web.Request) -> web.Response:
    zones = [
        {"id": i, "title": z["title"].replace("🚇 ", ""), "query": z["query"]}
        for i, z in enumerate(POPULAR_ZONES)
    ]
    return web.json_response({"zones": zones})


def _parse_coords(lat_raw: str | None, lon_raw: str | None) -> tuple[float, float] | None:
    if not lat_raw or not lon_raw:
        return None
    try:
        lat, lon = float(lat_raw), float(lon_raw)
    except ValueError:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon


def _format_dist(km: float) -> str:
    return f"{int(round(km * 1000))} м" if km < 1.0 else f"{km:.1f} км"


def resolve_stores_by_coords(lat: float, lon: float) -> dict:
    """Повертає найближчий магазин кожної мережі до координат користувача."""
    nearest = find_nearest_stores(lat, lon)
    fallback = resolve_stores("")
    resolved = {}
    for m in MARKETS:
        if m in nearest:
            st = nearest[m]
            resolved[m] = {
                "id": st["id"],
                "name": f"{st['name']} · {_format_dist(st['distance_km'])}",
                "raw_name": st["name"],
                "distance_km": st["distance_km"],
                "lat": st["lat"],
                "lon": st["lon"],
            }
        else:
            resolved[m] = fallback[m]
    return resolved


async def api_stores(request: web.Request) -> web.Response:
    q = request.query.get("q", "").strip()
    stores = resolve_stores(q)
    return web.json_response({"stores": stores})


async def api_nearest(request: web.Request) -> web.Response:
    coords = _parse_coords(request.query.get("lat"), request.query.get("lon"))
    if coords is None:
        return web.json_response({"error": "Некоректні координати геолокації"}, status=400)
    lat, lon = coords
    stores = resolve_stores_by_coords(lat, lon)
    return web.json_response({"lat": lat, "lon": lon, "stores": stores})


async def api_search(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip()
    location = request.query.get("location", "").strip()
    market = request.query.get("market", "all").strip().lower()
    lat_raw = request.query.get("lat")
    lon_raw = request.query.get("lon")
    coords = _parse_coords(lat_raw, lon_raw)

    if (lat_raw or lon_raw) and coords is None:
        return web.json_response({"error": "Некоректні координати геолокації"}, status=400)
    if len(query) < 2:
        return web.json_response({"error": "Введіть назву товару (мінімум 2 символи)"}, status=400)
    if len(query) > 80 or len(location) > 80:
        return web.json_response({"error": "Занадто довгий запит"}, status=400)
    if market != "all" and market not in MARKETS:
        return web.json_response({"error": "Невідома мережа"}, status=400)

    stores = resolve_stores_by_coords(*coords) if coords else resolve_stores(location)
    plan = await interpret_query(query)
    targets = MARKETS if market == "all" else (market,)

    results = await asyncio.gather(
        *[_run_smart(m, plan, stores[m]["id"]) for m in targets],
        return_exceptions=True,
    )

    payload = {}
    for m, res in zip(targets, results):
        if isinstance(res, Exception):
            logging.error("[WEB] %s: %s", m, res)
            payload[m] = {"title": MARKET_TITLES[m], "store": stores[m]["name"],
                          "items": [], "error": True}
        else:
            payload[m] = {"title": MARKET_TITLES[m], "store": stores[m]["name"],
                          "items": res, "error": False}

    items_map = {m: v["items"] for m, v in payload.items()}
    rows = group_products(items_map, plan["corrected"])
    sizes = collect_size_facets(items_map)
    return web.json_response({
        "query": query,
        "location": location,
        "ai": {
            "corrected": plan["corrected"],
            "was_corrected": plan["was_corrected"],
            "intent": plan["intent_label"],
            "hint": format_ai_hint(plan),
            "source": plan["source"],
        },
        "sizes": sizes,
        "results": payload,
        "rows": rows,
    })


async def _basket_item_search(item: dict, stores: dict) -> dict:
    name = item["name"]
    qty = item["qty"]
    max_price = item["max_price"]

    plan = await interpret_query(name)
    raw_batches = await asyncio.gather(
        *[_run_smart(m, plan, stores[m]["id"]) for m in MARKETS],
        return_exceptions=True,
    )

    by_market = {}
    for m, res in zip(MARKETS, raw_batches):
        if isinstance(res, Exception) or not isinstance(res, list):
            by_market[m] = {"fitting": [], "cheapest_over": None, "error": True}
            continue
        # Сортуємо: спочатку ті, що в наявності, і за зростанням ціни
        ordered = sorted(res, key=lambda x: (0 if x.get("in_stock", True) else 1, float(x.get("price") or 0)))
        if max_price and max_price > 0:
            fitting = [x for x in ordered if float(x.get("price") or 0) <= max_price][:12]
            over = [x for x in ordered if float(x.get("price") or 0) > max_price]
            cheapest_over = over[0] if over else None
        else:
            fitting = ordered[:12]
            cheapest_over = None
        by_market[m] = {"fitting": fitting, "cheapest_over": cheapest_over, "error": False}

    return {
        "id": item["id"],
        "name": name,
        "corrected": plan["corrected"],
        "qty": qty,
        "max_price": max_price,
        "by_market": by_market,
    }


async def api_basket(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Очікувався коректний JSON"}, status=400)

    raw_items = body.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return web.json_response({"error": "Додайте хоча б один товар у список"}, status=400)
    if len(raw_items) > 15:
        return web.json_response({"error": "Максимум 15 товарів за один підбір"}, status=400)

    location = str(body.get("location") or "").strip()
    if len(location) > 80:
        return web.json_response({"error": "Занадто довга назва локації"}, status=400)

    lat_val = body.get("lat")
    lon_val = body.get("lon")
    coords = _parse_coords(str(lat_val) if lat_val is not None else None,
                           str(lon_val) if lon_val is not None else None)
    if (lat_val is not None or lon_val is not None) and coords is None:
        return web.json_response({"error": "Некоректні координати геолокації"}, status=400)

    cleaned_items = []
    for idx, it in enumerate(raw_items):
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if len(name) < 2 or len(name) > 80:
            return web.json_response({"error": f"Некоректна назва товару #{idx + 1}"}, status=400)
        try:
            qty = int(it.get("qty") or 1)
            qty = max(1, min(99, qty))
        except (TypeError, ValueError):
            qty = 1
        raw_max = it.get("max_price")
        try:
            max_price = round(float(raw_max), 2) if raw_max not in (None, "", 0, "0") else 0.0
            if max_price < 0 or max_price > 99999:
                raise ValueError()
        except (TypeError, ValueError):
            return web.json_response({"error": f"Некоректний бюджет для «{name}»"}, status=400)

        cleaned_items.append({
            "id": str(it.get("id") or idx),
            "name": name,
            "qty": qty,
            "max_price": max_price,
        })

    if not cleaned_items:
        return web.json_response({"error": "Список порожній"}, status=400)

    stores = resolve_stores_by_coords(*coords) if coords else resolve_stores(location)
    evaluated = await asyncio.gather(*[_basket_item_search(it, stores) for it in cleaned_items])

    total_budget = round(sum(it["max_price"] * it["qty"] for it in cleaned_items if it["max_price"] > 0), 2)
    summary = {}
    for m in MARKETS:
        in_budget_count = 0
        found_any_count = 0
        total_in_budget = 0.0
        total_cheapest_all = 0.0
        for ev in evaluated:
            cell = ev["by_market"][m]
            q = ev["qty"]
            if cell["fitting"]:
                in_budget_count += 1
                found_any_count += 1
                p = float(cell["fitting"][0]["price"])
                total_in_budget += p * q
                total_cheapest_all += p * q
            elif cell["cheapest_over"]:
                found_any_count += 1
                total_cheapest_all += float(cell["cheapest_over"]["price"]) * q
        summary[m] = {
            "title": MARKET_TITLES[m],
            "store": stores[m]["name"],
            "in_budget_count": in_budget_count,
            "found_any_count": found_any_count,
            "total_items": len(evaluated),
            "total_in_budget": round(total_in_budget, 2),
            "total_cheapest_all": round(total_cheapest_all, 2),
        }

    ranked = sorted(
        MARKETS,
        key=lambda m: (
            -summary[m]["in_budget_count"],
            -summary[m]["found_any_count"],
            summary[m]["total_cheapest_all"] if summary[m]["found_any_count"] > 0 else 1e9,
        ),
    )
    best_market = ranked[0] if summary[ranked[0]]["found_any_count"] > 0 else None

    return web.json_response({
        "stores": stores,
        "total_budget": total_budget,
        "ranked_markets": list(ranked),
        "best_market": best_market,
        "summary": summary,
        "items": evaluated,
    })


CATALOG_CATEGORIES = [
    {"id": "all", "title": "🛒 Все", "queries": ["молоко", "хліб", "вода", "сік", "сир", "ковбаса", "філе куряче", "морозиво", "шоколад", "кава", "макарони", "пельмені"]},
    {"id": "dairy", "title": "🥛 Молочне", "queries": ["молоко", "кефір", "сметана"]},
    {"id": "drinks", "title": "🥤 Напої", "queries": ["вода", "кола", "сік"]},
    {"id": "bakery", "title": "🍞 Хліб і випічка", "queries": ["хліб", "батон", "булочка"]},
    {"id": "cheese", "title": "🧀 Сири та йогурти", "queries": ["сир", "йогурт", "масло вершкове"]},
    {"id": "meat", "title": "🥩 М'ясо та ковбаси", "queries": ["філе куряче", "ковбаса", "сосиски"]},
    {"id": "icecream", "title": "🍨 Морозиво", "queries": ["морозиво"]},
    {"id": "sweets", "title": "🍫 Солодощі", "queries": ["шоколад", "печиво", "цукерки"]},
    {"id": "snacks", "title": "🥨 Снеки", "queries": ["чіпси", "сухарики", "горішки"]},
    {"id": "coffee_tea", "title": "☕ Кава та чай", "queries": ["кава", "чай"]},
    {"id": "grocery", "title": "🍝 Бакалія", "queries": ["макарони", "рис", "олія соняшникова"]},
    {"id": "frozen", "title": "🥟 Заморозка", "queries": ["пельмені", "вареники"]},
]
_CATALOG_CAT_MAP = {c["id"]: c for c in CATALOG_CATEGORIES}
_CATALOG_CACHE: dict[tuple, tuple[float, dict]] = {}
_CATALOG_TTL = 300.0


async def _fetch_category_for_market(market: str, queries: list[str], store_id: str) -> list:
    sem = asyncio.Semaphore(4)

    async def _bounded(q: str) -> list:
        async with sem:
            return await _run(market, q, store_id)

    batches = await asyncio.gather(*[_bounded(q) for q in queries], return_exceptions=True)
    merged, seen = [], set()
    for b in batches:
        if not isinstance(b, list):
            continue
        for it in b:
            if float(it.get("price") or 0) <= 0:
                continue
            base_url = it["url"].split("?", 1)[0] if it.get("url") else ""
            key = base_url or it["name"].lower()
            if key not in seen:
                seen.add(key)
                merged.append(it)
    return merged


async def api_catalog(request: web.Request) -> web.Response:
    cat_id = (request.query.get("category") or "all").strip().lower()
    if cat_id not in _CATALOG_CAT_MAP:
        cat_id = "all"
    cat = _CATALOG_CAT_MAP[cat_id]

    location = request.query.get("location", "").strip()
    lat_raw = request.query.get("lat")
    lon_raw = request.query.get("lon")
    coords = _parse_coords(lat_raw, lon_raw)
    if (lat_raw or lon_raw) and coords is None:
        return web.json_response({"error": "Некоректні координати геолокації"}, status=400)
    if len(location) > 80:
        return web.json_response({"error": "Занадто довгий запит"}, status=400)

    stores = resolve_stores_by_coords(*coords) if coords else resolve_stores(location)
    cache_key = (cat_id, tuple((m, stores[m]["id"]) for m in MARKETS))
    now = time.monotonic()
    cached = _CATALOG_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CATALOG_TTL:
        return web.json_response(cached[1])

    results = await asyncio.gather(
        *[_fetch_category_for_market(m, cat["queries"], stores[m]["id"]) for m in MARKETS],
        return_exceptions=True,
    )

    items_map = {}
    errors = {}
    for m, res in zip(MARKETS, results):
        if isinstance(res, Exception) or not isinstance(res, list):
            if isinstance(res, Exception):
                logging.error("[CATALOG] %s: %s", m, res)
            items_map[m] = []
            errors[m] = True
        else:
            items_map[m] = res
            errors[m] = False

    rows = group_products(items_map, "")
    total_items = sum(len(v) for v in items_map.values())
    payload = {
        "categories": [{"id": c["id"], "title": c["title"]} for c in CATALOG_CATEGORIES],
        "category": {"id": cat["id"], "title": cat["title"]},
        "stores": stores,
        "errors": errors,
        "rows": rows,
        "total_items": total_items,
    }
    if total_items > 0:
        _CATALOG_CACHE[cache_key] = (now, payload)
        if len(_CATALOG_CACHE) > 64:
            oldest = min(_CATALOG_CACHE, key=lambda k: _CATALOG_CACHE[k][0])
            _CATALOG_CACHE.pop(oldest, None)
    return web.json_response(payload)


async def manifest_file(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "manifest.webmanifest", headers={"Content-Type": "application/manifest+json"})


async def service_worker_file(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "sw.js", headers={"Content-Type": "application/javascript", "Service-Worker-Allowed": "/"})


async def health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def static_fallback(request: web.Request) -> web.StreamResponse:
    name = request.match_info.get("name", "")
    if name not in _ALLOWED_STATIC or not (STATIC_DIR / name).is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(STATIC_DIR / name)


def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/manifest.webmanifest", manifest_file)
    app.router.add_get("/sw.js", service_worker_file)
    app.router.add_get("/api/zones", api_zones)
    app.router.add_get("/api/stores", api_stores)
    app.router.add_get("/api/nearest", api_nearest)
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/catalog", api_catalog)
    app.router.add_post("/api/basket", api_basket)
    if (BASE_DIR / "static").is_dir():
        app.router.add_static("/static/", STATIC_DIR, show_index=False)
    else:
        app.router.add_get("/static/{name}", static_fallback)
    return app


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    default_host = "0.0.0.0" if os.name != "nt" else "127.0.0.1"
    host = os.getenv("HOST", default_host)
    print(f"🌐 Вебзастосунок запущено: http://{host}:{port}")
    web.run_app(create_app(), host=host, port=port, print=None)
