"""Збирає актуальні координати магазинів Києва (Novus, АТБ, Сільпо, Фора) у stores_geo.json."""
import asyncio
import json
import re
from pathlib import Path
from curl_cffi import requests
from curl_cffi.requests import AsyncSession

OUT_PATH = Path(__file__).parent / "stores_geo.json"

FORA_GEO = [
    {"id": "3805", "name": "Фора (вул. В'ячеслава Чорновола, 27)", "lat": 50.4534, "lon": 30.4833},
    {"id": "3805", "name": "Фора (просп. Берестейський, 60 / КПІ)", "lat": 50.4548, "lon": 30.4508},
    {"id": "3805", "name": "Фора (просп. Миколи Бажана, 30 / Позняки)", "lat": 50.3976, "lon": 30.6353},
    {"id": "3805", "name": "Фора (бул. Вацлава Гавела, 4 / Відрадний)", "lat": 50.4408, "lon": 30.4227},
    {"id": "3805", "name": "Фора (бул. Миколи Руденка, 7Б / Борщагівка)", "lat": 50.4272, "lon": 30.3765},
]


def fetch_atb() -> list[dict]:
    url = "https://www.atbmarket.com/site/getstoreattr?city=395&generator=0&help_point=0&scan_buy=0&store_number="
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.atbmarket.com/store-map",
    }
    resp = requests.Session(impersonate="chrome").get(url, headers=headers, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    coords_by_id = {}
    for c in data.get("coordinates", []):
        try:
            coords_by_id[str(c["id"])] = (float(c["lat"]), float(c["lng"]))
        except (KeyError, TypeError, ValueError):
            pass

    pattern = re.compile(r"<option\s+value='(\d+)'[^>]*?storenum='(\d+)'[^>]*>(.*?)</option>")
    stores = []
    for store_id, store_num, raw_addr in pattern.findall(data.get("optselect", "")):
        if store_id not in coords_by_id:
            continue
        addr = raw_addr.replace("&quot;", '"').replace("\xa0", " ").strip()
        lat, lon = coords_by_id[store_id]
        stores.append({
            "market": "atb",
            "id": store_id,
            "name": f"АТБ №{store_num} ({addr})",
            "lat": round(lat, 6),
            "lon": round(lon, 6),
        })
    return stores


async def fetch_novus() -> list[dict]:
    headers = {"Accept-Language": "uk", "Origin": "https://novus.zakaz.ua"}
    async with AsyncSession(impersonate="chrome") as s:
        r = await s.get("https://stores-api.zakaz.ua/stores/?retail_chain=novus", headers=headers, timeout=20)
        r.raise_for_status()
        raw = r.json()
        items = raw.get("results", raw) if isinstance(raw, dict) else raw

        candidates = []
        seen_names = set()
        for it in items:
            addr = it.get("address") or {}
            if it.get("city") != "kiev" and addr.get("city") != "Київ":
                continue
            coords = addr.get("coords") or {}
            lat, lon = coords.get("lat"), coords.get("lng")
            if lat is None or lon is None:
                continue
            street = addr.get("street", "")
            building = addr.get("building", "")
            label = f"{street}, {building}".strip(", ") or it.get("name", "Novus")
            key = label.lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            candidates.append({
                "market": "novus",
                "id": str(it["id"]),
                "name": f"Novus ({label})",
                "lat": round(float(lat), 6),
                "lon": round(float(lon), 6),
            })

        async def check(st):
            try:
                resp = await s.get(
                    f"https://stores-api.zakaz.ua/stores/{st['id']}/products/search/",
                    params={"q": "молоко", "page": 1, "per_page": 1},
                    headers=headers,
                    timeout=15,
                )
                if resp.status_code == 200 and resp.json().get("results"):
                    return st
            except Exception:
                pass
            return None

        checked = await asyncio.gather(*[check(c) for c in candidates])
    return [c for c in checked if c]


async def fetch_silpo() -> list[dict]:
    headers = {"Accept": "application/json", "Origin": "https://silpo.ua", "Referer": "https://silpo.ua/"}
    async with AsyncSession(impersonate="chrome") as s:
        r = await s.get("https://sf-ecom-api.silpo.ua/v1/uk/branches", headers=headers, timeout=30)
        r.raise_for_status()
        kyiv = [b for b in r.json().get("items", []) if b.get("cityFull") == "Київ" and b.get("latitude") and b.get("longitude")]

        sem = asyncio.Semaphore(10)

        async def check(b):
            async with sem:
                p = {"limit": 1, "offset": 0, "deliveryType": "DeliveryHome",
                     "includeChildCategories": "true", "sortBy": "productsList",
                     "sortDirection": "desc", "inStock": "true", "search": "молоко"}
                try:
                    resp = await s.get(f"https://sf-ecom-api.silpo.ua/v1/uk/branches/{b['branchId']}/products",
                                       params=p, headers=headers, timeout=15)
                    if resp.status_code == 200 and resp.json().get("items"):
                        return {
                            "market": "silpo",
                            "id": b["branchId"],
                            "name": f"Сільпо ({b['addressFull']})",
                            "lat": round(float(b["latitude"]), 6),
                            "lon": round(float(b["longitude"]), 6),
                        }
                except Exception:
                    pass
                return None

        checked = await asyncio.gather(*[check(b) for b in kyiv])
    return [c for c in checked if c]


def main():
    atb = fetch_atb()
    print(f"ATB Kyiv with coords: {len(atb)}")
    novus = asyncio.run(fetch_novus())
    print(f"Novus Kyiv verified with products & coords: {len(novus)}")
    silpo = asyncio.run(fetch_silpo())
    print(f"Silpo Kyiv verified with products & coords: {len(silpo)}")
    fora = [{"market": "fora", **f} for f in FORA_GEO]
    print(f"Fora Kyiv points: {len(fora)}")

    all_geo = novus + atb + silpo + fora
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(all_geo, f, ensure_ascii=False, indent=1)
    print(f"Saved {len(all_geo)} total stores to {OUT_PATH}")


if __name__ == "__main__":
    main()
