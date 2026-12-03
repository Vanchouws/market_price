import logging
import asyncio
from curl_cffi.requests import AsyncSession
from brands import BRAND_ALIASES, expand_queries

# Загальний каталог Сільпо (перевірено: API повертає товари). Використовується як запасний варіант.
DEFAULT_SILPO_BRANCH = "00000000-0000-0000-0000-000000000000"


class SilpoParser:
    def __init__(self):
        self.headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
            "Origin": "https://silpo.ua",
            "Referer": "https://silpo.ua/",
        }

    async def _fetch_single(self, session: AsyncSession, query: str, branch_id: str, limit: int) -> list:
        url = f"https://sf-ecom-api.silpo.ua/v1/uk/branches/{branch_id}/products"
        params = {
            "limit": limit,
            "offset": 0,
            "deliveryType": "DeliveryHome",
            "includeChildCategories": "true",
            "sortBy": "productsList",
            "sortDirection": "desc",
            "inStock": "true",
            "search": query,
        }

        try:
            resp = await session.get(url, params=params, headers=self.headers, timeout=12)
            if resp.status_code != 200:
                logging.warning(f"[SILPO API] Помилка {resp.status_code} для '{query}' (branch={branch_id})")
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
                product_url = f"https://silpo.ua/product/{slug}" if slug else ""
                icon = item.get("icon") or ""
                image_url = f"https://images.silpo.ua/products/300x300/webp/{icon}" if icon else ""

                parsed.append({
                    "id": str(item.get("id", "")),
                    "name": str(item.get("title", "Товар")).strip(),
                    "price": price,
                    "old_price": old_price,
                    "in_stock": True,
                    "url": product_url,
                    "size": str(item.get("displayRatio") or ""),
                    "image": image_url,
                })

            logging.info(f"[SILPO API] Пошук '{query}' (branch={branch_id[:8]}...) -> отримано {len(parsed)} товарів")
            return parsed
        except Exception as e:
            logging.error(f"[SILPO API] Помилка запиту '{query}': {e}")
            return []

    async def search(self, query: str, branch_id: str = DEFAULT_SILPO_BRANCH, limit: int = 45) -> list:
        target_branch = str(branch_id) if branch_id else DEFAULT_SILPO_BRANCH
        queries = expand_queries(query)

        async with AsyncSession(impersonate="chrome") as session:
            tasks = [self._fetch_single(session, q, target_branch, limit) for q in queries]
            batches = await asyncio.gather(*tasks, return_exceptions=True)
            merged = self._merge_batches(batches)

            if not merged and target_branch != DEFAULT_SILPO_BRANCH:
                fb_tasks = [self._fetch_single(session, q, DEFAULT_SILPO_BRANCH, limit) for q in queries]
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
