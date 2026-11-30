"""Вебзастосунок MarketPrice Kyiv (aiohttp).

Використовує ті самі парсери, що й Telegram-бот.
Запуск:  py webapp.py   ->  http://localhost:8080
"""
import asyncio
import logging
import os
from pathlib import Path

from aiohttp import web
from dotenv import load_dotenv

from parser import search_novus
from atb_parser import ATBParser
from silpo_parser import SilpoParser, DEFAULT_SILPO_BRANCH
from fora_parser import ForaParser, DEFAULT_FORA_FILIAL
from locations import find_stores_by_street, find_nearest_stores, POPULAR_ZONES
from matching import group_products
from smart_search import interpret_query, filter_and_rank, format_ai_hint

load_dotenv()
logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static" if (BASE_DIR / "static").is_dir() else BASE_DIR
_ALLOWED_STATIC = {"style.css", "app.js", "icon-192.png", "icon-512.png", "manifest.webmanifest", "sw.js"}

MARKETS = ("novus", "atb", "silpo", "fora")
MARKET_TITLES = {"novus": "Novus", "atb": "АТБ", "silpo": "Сільпо", "fora": "Фора"}
PER_MARKET_LIMIT = 30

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
        out.append({
            "name": str(it.get(name_key) or "Товар"),
            "price": float(it.get(price_key) or 0),
            "old_price": it.get("old_price"),
            "in_stock": bool(it.get("in_stock", True)),
            "url": it.get("url") or "",
            "size": it.get("size") or "",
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

    rows = group_products({m: v["items"] for m, v in payload.items()}, plan["corrected"])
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
        "results": payload,
        "rows": rows,
    })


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
