import asyncio
import logging
from curl_cffi.requests import AsyncSession
from brands import BRAND_ALIASES, expand_queries

NOVUS_STORE_MAP = {
    "all": "48201070",
    "novus_skymall": "48201070",       # пр-т Романа Шухевича, 2Т (SkyMall)
    "novus_kurbasa": "48201029",       # пр-т Леся Курбаса, 19А
    "novus_retroville": "48201105",    # пр-т Європейського Союзу, 47 (Retroville)
    "novus_osokorky": "48201031",      # Дніпровська набережна, 17А
    "novus_bazhana": "48201030",       # пр-т Миколи Бажана, 8
    "novus_zdolbunivska": "48201053",  # вул. Здолбунівська, 7Г
    "novus_brovarskyi": "48201028",    # Броварський пр-т, 17
    "novus_druzhby": "48201040",       # бул. Миколи Міхновського (Дружби Народів), 16А
    "novus_spaska": "48201062",        # вул. Спаська, 5 (Поділ)
    "novus_palladina": "48201025",     # пр-т Академіка Палладіна, 7А
}


async def _fetch_novus_single(session: AsyncSession, query: str, zakaz_store_id: str, limit: int) -> list[dict]:
    url = f"https://stores-api.zakaz.ua/stores/{zakaz_store_id}/products/search/"
    params = {
        "q": query,
        "page": 1,
        "per_page": limit,
    }
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "uk",
        "Origin": "https://novus.zakaz.ua",
        "Referer": "https://novus.zakaz.ua/",
    }

    try:
        resp = await session.get(url, params=params, headers=headers, timeout=12)
        if resp.status_code != 200:
            logging.warning(f"[NOVUS API] Статус {resp.status_code} для '{query}' (store={zakaz_store_id})")
            return []

        data = resp.json()
        results = data.get("results", [])
        products = []

        for item in results:
            if not isinstance(item, dict):
                continue

            price_kop = item.get("price", 0)
            price = round(price_kop / 100, 2) if price_kop else 0.0
            if price <= 0:
                continue

            # Перевірка старої акційної ціни (у zakaz.ua буває в discount.old_price або old_price у копійках)
            old_price = None
            discount = item.get("discount")
            raw_old_kop = None
            if isinstance(discount, dict) and discount.get("old_price"):
                raw_old_kop = discount.get("old_price")
            elif item.get("old_price"):
                raw_old_kop = item.get("old_price")

            if raw_old_kop:
                val = round(raw_old_kop / 100, 2)
                if val > price:
                    old_price = val

            in_stock = bool(item.get("in_stock", True))
            img = item.get("img") or {}
            image_url = (img.get("s350x350") or img.get("s200x200") or img.get("s150x150") or "") if isinstance(img, dict) else ""

            products.append({
                "id": str(item.get("ean") or item.get("sku") or ""),
                "title": str(item.get("title", "Товар")).strip(),
                "min_price": price,
                "old_price": old_price,
                "in_stock": in_stock,
                "url": item.get("web_url", ""),
                "image": str(image_url),
            })

        logging.warning(f"[NOVUS API] Запит '{query}' (store={zakaz_store_id}) -> знайдено {len(products)} товарів")
        return products
    except Exception as e:
        logging.error(f"[NOVUS API] Помилка для '{query}': {e}")
        return []


async def search_novus(query: str, store_id: str = "all", limit: int = 45) -> dict:
    sid = str(store_id or "")
    zakaz_store_id = sid if sid.isdigit() else NOVUS_STORE_MAP.get(sid, "48201070")
    queries = expand_queries(query)

    async with AsyncSession(impersonate="chrome") as session:
        tasks = [_fetch_novus_single(session, q, zakaz_store_id, limit) for q in queries]
        batches = await asyncio.gather(*tasks, return_exceptions=True)

        merged = []
        seen = set()
        for batch in batches:
            if not isinstance(batch, list):
                continue
            for item in batch:
                key = item["id"] if item["id"] else item["title"].lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(item)

        # Якщо у конкретному магазині Novus порожньо — робимо фолбек на базовий київський склад (SkyMall)
        if not merged and zakaz_store_id != "48201070":
            fb_tasks = [_fetch_novus_single(session, q, "48201070", limit) for q in queries]
            fb_batches = await asyncio.gather(*fb_tasks, return_exceptions=True)
            for batch in fb_batches:
                if not isinstance(batch, list):
                    continue
                for item in batch:
                    key = item["id"] if item["id"] else item["title"].lower()
                    if key not in seen:
                        seen.add(key)
                        merged.append(item)

    return {"products": merged[:limit]}
