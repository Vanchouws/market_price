import logging
import asyncio
import uuid
from curl_cffi.requests import AsyncSession
from brands import BRAND_ALIASES, expand_queries

DEFAULT_FORA_FILIAL = 3805


class ForaParser:
    def __init__(self):
        self.url = "https://api.catalog.ecom.fora.ua/api/2.0/exec/EcomCatalogGlobal"
        self.headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
            "Content-Type": "application/json",
            "Origin": "https://fora.ua",
            "Referer": "https://fora.ua/",
            "user-uid": str(uuid.uuid4()),
        }

    async def _fetch_single(self, session: AsyncSession, query: str, filial_id: int, limit: int) -> list:
        payload = {
            "method": "GetSimpleCatalogItems",
            "data": {
                "merchantId": 2,
                "customFilter": query,
                "deliveryType": 2,
                "filialId": filial_id,
                "From": 1,
                "To": limit,
            },
        }

        try:
            resp = await session.post(self.url, json=payload, headers=self.headers, timeout=12)
            if resp.status_code != 200:
                logging.warning(f"[FORA API] Помилка {resp.status_code} для '{query}' (filial={filial_id})")
                return []

            data = resp.json()
            items = data.get("items", [])
            parsed = []

            for item in items:
                if not isinstance(item, dict):
                    continue

                price = float(item.get("price") or 0)
                if price <= 0:
                    continue

                raw_old = item.get("oldPrice")
                old_price = float(raw_old) if raw_old and float(raw_old) > price else None

                slug = item.get("slug", "")
                product_url = f"https://fora.ua/product/{slug}" if slug else ""
                in_stock = int(item.get("storeQuantity") or 1) > 0
                raw_img = str(item.get("mainImage") or "")
                image_url = "" if "no_photo" in raw_img else raw_img

                parsed.append({
                    "id": str(item.get("id", "")),
                    "name": str(item.get("name") or item.get("title") or "Товар").strip(),
                    "price": price,
                    "old_price": old_price,
                    "in_stock": in_stock,
                    "url": product_url,
                    "size": str(item.get("unit") or ""),
                    "image": image_url,
                })

            logging.info(f"[FORA API] Пошук '{query}' (filial={filial_id}) -> отримано {len(parsed)} товарів")
            return parsed
        except Exception as e:
            logging.error(f"[FORA API] Помилка запиту '{query}': {e}")
            return []

    async def search(self, query: str, filial_id: int | str = DEFAULT_FORA_FILIAL, limit: int = 45) -> list:
        try:
            target_filial = int(filial_id) if filial_id else DEFAULT_FORA_FILIAL
        except (ValueError, TypeError):
            target_filial = DEFAULT_FORA_FILIAL

        queries = expand_queries(query)

        async with AsyncSession(impersonate="chrome") as session:
            tasks = [self._fetch_single(session, q, target_filial, limit) for q in queries]
            batches = await asyncio.gather(*tasks, return_exceptions=True)
            merged = self._merge_batches(batches)

            if not merged and target_filial != DEFAULT_FORA_FILIAL:
                fb_tasks = [self._fetch_single(session, q, DEFAULT_FORA_FILIAL, limit) for q in queries]
                fb_batches = await asyncio.gather(*fb_tasks, return_exceptions=True)
                merged = self._merge_batches(fb_batches)

        return merged[:limit]

    def _merge_batches(self, batches: list) -> list:
        seen = set()
        merged = []
        for batch in batches:
            if not isinstance(batch, list):
                continue
            for item in batch:
                key = item["id"] if item["id"] else item["name"].lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(item)
        return merged
