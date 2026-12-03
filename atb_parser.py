import asyncio
import logging
import os
import random
import string
import time
import uuid
from dotenv import load_dotenv
from curl_cffi.requests import AsyncSession
from brands import BRAND_ALIASES, expand_queries

load_dotenv()


def _random_q(length: int = 6) -> str:
    chars = string.ascii_lowercase + string.digits
    return "".join(random.choices(chars, k=length))


class ATBParser:
    def __init__(self):
        self.base_url = "https://api.multisearch.io/"
        self.api_id = "11280"
        self.api_key = os.getenv("ATB_API_KEY", "8a3d26adf4277edad53bff5b966f445c")
        self.uid = str(uuid.uuid4())
        self.headers = {
            "Accept": "*/*",
            "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
            "Origin": "https://www.atbmarket.com",
            "Referer": "https://www.atbmarket.com/",
        }

    def _flatten_items(self, container) -> list[dict]:
        """Рекурсивно дістає всі словники товарів (враховуючи вкладені списки items: [[{...}]])"""
        found = []
        if isinstance(container, dict):
            if "name" in container and ("price" in container or "final_price" in container):
                found.append(container)
            else:
                for val in container.values():
                    if isinstance(val, (list, dict)):
                        found.extend(self._flatten_items(val))
        elif isinstance(container, list):
            for elem in container:
                found.extend(self._flatten_items(elem))
        return found

    def _parse_items_list(self, items: list[dict]) -> list:
        parsed = []
        for item in items:
            raw_price = item.get("price") or item.get("final_price") or 0
            try:
                price = float(str(raw_price).replace(",", "."))
            except ValueError:
                price = 0.0

            if price <= 0:
                continue

            raw_old_price = item.get("oldprice") or item.get("old_price") or item.get("base_price")
            old_price = None
            if raw_old_price:
                try:
                    val = float(str(raw_old_price).replace(",", "."))
                    if val > price:
                        old_price = val
                except ValueError:
                    pass

            presence = item.get("is_presence")
            if presence is None:
                presence = item.get("in_stock", True)
            in_stock = bool(presence) and str(presence) != "0"

            url = item.get("url", "")
            if url and url.startswith("/"):
                url = f"https://www.atbmarket.com{url}"

            parsed.append({
                "id": str(item.get("id", "")),
                "name": str(item.get("name") or item.get("title") or "Товар").strip(),
                "price": price,
                "old_price": old_price,
                "in_stock": in_stock,
                "url": url,
                "image": str(item.get("picture") or ""),
            })
        return parsed

    async def _fetch_single(self, session: AsyncSession, query: str, store_id: str | None) -> list:
        q_token = _random_q()
        params = {
            "id": self.api_id,
            "key": self.api_key,
            "lang": "uk",
            "m": str(int(time.time() * 1000)),
            "q": q_token,
            "query": query,
            "s": "large",
            "uid": self.uid,
        }
        if store_id:
            params["location"] = str(store_id)

        try:
            resp = await session.get(self.base_url, params=params, headers=self.headers, timeout=12)
            if resp.status_code != 200:
                logging.warning(f"[ATB API] Статус {resp.status_code} для '{query}' (loc={store_id})")
                return []

            data = resp.json()
            raw_items = self._flatten_items(data.get("results", data))
            parsed = self._parse_items_list(raw_items)

            if not parsed:
                params_alt = dict(params)
                params_alt["categories"] = "0"
                params_alt["m"] = str(int(time.time() * 1000))
                resp2 = await session.get(self.base_url, params=params_alt, headers=self.headers, timeout=12)
                if resp2.status_code == 200:
                    data2 = resp2.json()
                    raw_items2 = self._flatten_items(data2.get("results", data2))
                    parsed = self._parse_items_list(raw_items2)

            logging.info(f"[ATB API] Запит '{query}' (loc={store_id}) -> знайдено {len(parsed)} товарів")
            return parsed
        except Exception as e:
            logging.error(f"[ATB API] Помилка запиту '{query}': {e}")
            return []

    async def search(self, query: str, store_id: str = "1154", limit: int = 45) -> list:
        queries = expand_queries(query)
        
        async with AsyncSession(impersonate="chrome") as session:
            tasks = [self._fetch_single(session, q, store_id) for q in queries]
            batches = await asyncio.gather(*tasks, return_exceptions=True)
            merged = self._merge_batches(batches)

            if not merged and str(store_id) != "1154":
                fb_tasks = [self._fetch_single(session, q, "1154") for q in queries]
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
