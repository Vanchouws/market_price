(() => {
  const CARD_PAGE = 5;
  const ROW_PAGE = 20;
  const CATALOG_PAGE = 24;
  const LS_CART = "marketprice_shopping_list_v1";
  const LS_PREFS = "marketprice_prefs_v1";
  const MARKETS = [
    { key: "novus", label: "🟢 Novus", short: "Novus" },
    { key: "atb", label: "🔵 АТБ", short: "АТБ" },
    { key: "silpo", label: "🟠 Сільпо", short: "Сільпо" },
    { key: "fora", label: "🔴 Фора", short: "Фора" },
  ];

  const $ = (id) => document.getElementById(id);
  const safeUrl = (u) => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : "");
  const fmt = (n) => Number(n).toFixed(2) + " грн";

  const loadLS = (key, fallback) => {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  };
  const saveLS = (key, val) => {
    try {
      localStorage.setItem(key, JSON.stringify(val));
    } catch {
      /* переповнений або заблокований storage */
    }
  };

  // --- СТАН ---
  const prefs = loadLS(LS_PREFS, { location: "", market: "all", history: [], activeTab: "search" });
  let cart = loadLS(LS_CART, []);
  if (!Array.isArray(cart)) cart = [];

  let market = prefs.market || "all";
  let viewMode = "common";
  let sortBy = "matches";
  let filterText = "";
  let onlyStock = false;
  let onlyPromo = false;
  let selectedSizes = new Set();
  let lastData = null;
  let userCoords = null;
  let cartFilter = "all";
  let cartSort = "newest";
  let cartQuery = "";
  let toastTimer = null;
  let basketData = null;
  let selectedBasketMarket = null;
  let basketPicks = {};

  const form = $("search-form");
  const qInput = $("q");
  const locationInput = $("location");
  const statusEl = $("status");
  const aiHintEl = $("ai-hint");
  const statsEl = $("stats-panel");
  const toolbarEl = $("toolbar");
  const resultsEl = $("results");
  const geoBtn = $("geo-btn");
  const mapBtn = $("map-btn");
  const mapWrap = $("map-wrap");
  const geoInfo = $("geo-info");

  let mapInstance = null;
  let mapLayerGroup = null;
  let lastNearestStores = null;
  let catalogCategory = "all";
  let catalogData = null;
  let catalogLocKey = "";
  let catalogVisible = CATALOG_PAGE;
  let catalogLoading = false;

  // Відновлення збережених налаштувань
  if (prefs.location) locationInput.value = prefs.location;
  $("markets").querySelectorAll(".chip").forEach((c) => {
    c.classList.toggle("active", c.dataset.market === market);
  });

  function savePrefs() {
    let activeTab = "search";
    if (!$("panel-cart").hidden) activeTab = "cart";
    else if (!$("panel-catalog").hidden) activeTab = "catalog";
    saveLS(LS_PREFS, {
      location: locationInput.value.trim(),
      market,
      history: (prefs.history || []).slice(0, 6),
      activeTab,
    });
  }

  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 2200);
  }

  function setFieldError(inputEl, errEl, msg) {
    if (msg) {
      inputEl.classList.add("input-error");
      errEl.textContent = "⚠️ " + msg;
      errEl.hidden = false;
    } else {
      inputEl.classList.remove("input-error");
      errEl.textContent = "";
      errEl.hidden = true;
    }
  }

  function setStatus(text, isError = false) {
    statusEl.textContent = text;
    statusEl.classList.toggle("error", isError);
  }

  // --- ВКЛАДКИ ---
  function switchTab(tab) {
    const target = tab === "cart" || tab === "catalog" ? tab : "search";
    $("panel-search").hidden = target !== "search";
    $("panel-catalog").hidden = target !== "catalog";
    $("panel-cart").hidden = target !== "cart";

    $("tab-btn-search").classList.toggle("active", target === "search");
    $("tab-btn-catalog").classList.toggle("active", target === "catalog");
    $("tab-btn-cart").classList.toggle("active", target === "cart");

    $("tab-btn-search").setAttribute("aria-selected", String(target === "search"));
    $("tab-btn-catalog").setAttribute("aria-selected", String(target === "catalog"));
    $("tab-btn-cart").setAttribute("aria-selected", String(target === "cart"));
    savePrefs();
    if (target === "cart") renderCart();
    if (target === "catalog") ensureCatalogLoaded();
  }

  $("tab-btn-search").addEventListener("click", () => switchTab("search"));
  $("tab-btn-catalog").addEventListener("click", () => switchTab("catalog"));
  $("tab-btn-cart").addEventListener("click", () => switchTab("cart"));
  if ($("open-catalog-btn")) {
    $("open-catalog-btn").addEventListener("click", () => switchTab("catalog"));
  }
  if ($("catalog-change-loc")) {
    $("catalog-change-loc").addEventListener("click", () => {
      switchTab("search");
      locationInput.focus();
    });
  }

  // --- ІСТОРІЯ ПОШУКУ ---
  function renderHistory() {
    const hist = prefs.history || [];
    const wrap = $("history-wrap");
    const box = $("history-chips");
    box.replaceChildren();
    if (!hist.length) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;
    hist.forEach((term) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip chip-mini";
      b.textContent = term;
      b.addEventListener("click", () => {
        qInput.value = term;
        setFieldError(qInput, $("q-error"), "");
        form.requestSubmit();
      });
      box.appendChild(b);
    });
  }

  function pushHistory(term) {
    const clean = term.trim();
    if (!clean) return;
    prefs.history = [clean, ...(prefs.history || []).filter((x) => x.toLowerCase() !== clean.toLowerCase())].slice(0, 6);
    savePrefs();
    renderHistory();
  }

  // --- ГЕОЛОКАЦІЯ, КАРТА ТА РАЙОНИ ---
  function clearGeo() {
    userCoords = null;
    lastNearestStores = null;
    geoBtn.classList.remove("active");
    if (mapBtn) mapBtn.classList.remove("active");
    geoInfo.hidden = true;
    geoInfo.classList.remove("error");
    geoInfo.replaceChildren();
    if (mapLayerGroup) mapLayerGroup.clearLayers();
  }

  function showGeoInfo(stores, label = "📍 Найближчі магазини поруч із вами:") {
    geoInfo.hidden = false;
    geoInfo.classList.remove("error");
    geoInfo.replaceChildren();
    const title = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = label;
    title.appendChild(strong);

    const list = document.createElement("div");
    list.className = "geo-list";
    MARKETS.forEach((m) => {
      const s = stores[m.key];
      if (!s) return;
      const item = document.createElement("span");
      item.textContent = `${m.label}: ${s.name}`;
      list.appendChild(item);
    });
    const catWrap = document.createElement("div");
    catWrap.className = "geo-catalog-row";
    const catBtn = document.createElement("button");
    catBtn.type = "button";
    catBtn.className = "geo-catalog-btn";
    catBtn.textContent = "🛍️ Відкрити каталог цих магазинів";
    catBtn.addEventListener("click", () => switchTab("catalog"));
    catWrap.appendChild(catBtn);
    geoInfo.append(title, list, catWrap);
  }

  function showGeoError(msg) {
    userCoords = null;
    geoBtn.classList.remove("active");
    mapBtn.classList.remove("active");
    geoInfo.hidden = false;
    geoInfo.classList.add("error");
    geoInfo.textContent = "⚠️ " + msg;
  }

  function updateMapMarkers(lat, lon, stores) {
    if (!mapInstance || !mapLayerGroup || typeof L === "undefined") return;
    mapLayerGroup.clearLayers();

    const userPin = L.circleMarker([lat, lon], {
      radius: 9,
      color: "#1e3a8a",
      fillColor: "#2563eb",
      fillOpacity: 0.95,
      weight: 3,
    }).bindPopup("📍 Обрана точка");
    userPin.addTo(mapLayerGroup);

    const colors = { novus: "#16a34a", atb: "#2563eb", silpo: "#f97316", fora: "#dc2626" };
    MARKETS.forEach((m) => {
      const s = stores && stores[m.key];
      if (!s || s.lat == null || s.lon == null) return;
      L.polyline([[lat, lon], [s.lat, s.lon]], {
        color: colors[m.key],
        weight: 2,
        dashArray: "5, 6",
        opacity: 0.65,
      }).addTo(mapLayerGroup);
      L.circleMarker([s.lat, s.lon], {
        radius: 7,
        color: "#ffffff",
        fillColor: colors[m.key],
        fillOpacity: 0.95,
        weight: 2,
      }).bindPopup(`<b>${m.label}</b><br>${s.name}`).addTo(mapLayerGroup);
    });
  }

  async function applyCoordsSelection(lat, lon, source) {
    const r = await fetch(`/api/nearest?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || "Не вдалося знайти магазини");

    $("zones").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
    locationInput.value = "";
    setFieldError(locationInput, $("loc-error"), "");

    userCoords = { lat, lon };
    lastNearestStores = data.stores;
    geoBtn.classList.toggle("active", source === "geo");
    mapBtn.classList.toggle("active", source === "map");

    const heading = source === "map"
      ? `🗺️ Найближчі магазини до точки (${lat.toFixed(4)}, ${lon.toFixed(4)}):`
      : "📍 Найближчі магазини поруч із вами:";
    showGeoInfo(data.stores, heading);
    updateMapMarkers(lat, lon, data.stores);
    savePrefs();
  }

  if (mapBtn) mapBtn.addEventListener("click", () => {
    const opening = mapWrap.hidden;
    if (!opening) {
      mapWrap.hidden = true;
      return;
    }
    if (typeof L === "undefined") {
      showGeoError("Не вдалося завантажити карту. Перевірте підключення до інтернету.");
      return;
    }
    mapWrap.hidden = false;
    if (!mapInstance) {
      const startLat = userCoords ? userCoords.lat : 50.4501;
      const startLon = userCoords ? userCoords.lon : 30.5234;
      mapInstance = L.map("map-canvas").setView([startLat, startLon], 12);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: "© OpenStreetMap",
        maxZoom: 19,
      }).addTo(mapInstance);
      mapLayerGroup = L.layerGroup().addTo(mapInstance);
      mapInstance.on("click", async (ev) => {
        try {
          await applyCoordsSelection(ev.latlng.lat, ev.latlng.lng, "map");
        } catch (err) {
          showGeoError(err.message);
        }
      });
    }
    setTimeout(() => {
      mapInstance.invalidateSize();
      if (userCoords && lastNearestStores) {
        mapInstance.setView([userCoords.lat, userCoords.lon], Math.max(mapInstance.getZoom(), 13));
        updateMapMarkers(userCoords.lat, userCoords.lon, lastNearestStores);
      }
    }, 60);
  });

  geoBtn.addEventListener("click", () => {
    if (geoBtn.classList.contains("active")) {
      clearGeo();
      return;
    }
    if (!navigator.geolocation) {
      showGeoError("Ваш браузер не підтримує геолокацію.");
      return;
    }
    $("zones").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
    locationInput.value = "";
    setFieldError(locationInput, $("loc-error"), "");
    geoBtn.disabled = true;
    geoBtn.textContent = "⏳ Визначаю…";

    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        try {
          await applyCoordsSelection(pos.coords.latitude, pos.coords.longitude, "geo");
        } catch (err) {
          showGeoError(err.message);
        } finally {
          geoBtn.disabled = false;
          geoBtn.textContent = "📍 Моя геолокація";
        }
      },
      (err) => {
        geoBtn.disabled = false;
        geoBtn.textContent = "📍 Моя геолокація";
        const msgs = {
          1: "Доступ до геолокації заборонено. Дозвольте його у браузері або оберіть район нижче.",
          2: "Не вдалося визначити координати пристрою.",
          3: "Час очікування геолокації вийшов. Спробуйте ще раз.",
        };
        showGeoError(msgs[err.code] || "Помилка геолокації.");
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 }
    );
  });

  async function loadZones() {
    try {
      const r = await fetch("/api/zones");
      const { zones } = await r.json();
      const box = $("zones");
      const savedLoc = locationInput.value.trim().toLowerCase();
      zones.forEach((z) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip" + (savedLoc && savedLoc === z.query.toLowerCase() ? " active" : "");
        b.textContent = "🚇 " + z.title;
        b.addEventListener("click", () => {
          const active = b.classList.contains("active");
          clearGeo();
          box.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
          if (active) {
            locationInput.value = "";
          } else {
            b.classList.add("active");
            locationInput.value = z.query;
          }
          setFieldError(locationInput, $("loc-error"), "");
          savePrefs();
        });
        box.appendChild(b);
      });
    } catch {
      /* райони — необов'язкові, ручний ввід працює */
    }
  }

  qInput.addEventListener("input", () => setFieldError(qInput, $("q-error"), ""));
  locationInput.addEventListener("input", () => {
    clearGeo();
    $("zones").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
    setFieldError(locationInput, $("loc-error"), "");
    savePrefs();
  });

  $("markets").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    market = btn.dataset.market;
    $("markets").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === btn));
    savePrefs();
  });

  // --- ЕКСПОРТ CSV ---
  function downloadCsv(filename, rows) {
    const esc = (v) => '"' + String(v ?? "").replace(/"/g, '""') + '"';
    const csv = "\uFEFF" + rows.map((r) => r.map(esc).join(";")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      URL.revokeObjectURL(a.href);
      a.remove();
    }, 100);
    showToast("⬇️ Файл CSV завантажено");
  }

  function exportSearchCsv(data) {
    const header = ["Товар", "Кількість мереж", "Novus (грн)", "АТБ (грн)", "Сільпо (грн)", "Фора (грн)", "Найдешевше у", "Різниця (грн)"];
    const body = getFilteredRows(data).map((r) => [
      r.title,
      r.count,
      r.cells.novus ? r.cells.novus.price.toFixed(2) : "",
      r.cells.atb ? r.cells.atb.price.toFixed(2) : "",
      r.cells.silpo ? r.cells.silpo.price.toFixed(2) : "",
      r.cells.fora ? r.cells.fora.price.toFixed(2) : "",
      (r.best || []).map((k) => MARKETS.find((m) => m.key === k)?.short || k).join(", "),
      r.diff ? r.diff.toFixed(2) : "0.00",
    ]);
    const safeName = (data.query || "search").replace(/[^\wа-яіїєґ\-]+/gi, "_");
    downloadCsv(`marketprice_${safeName}.csv`, [header, ...body]);
  }

  // --- АНАЛІТИКА ТА ДІАГРАМА ПОШУКУ ---
  function renderStats(data) {
    const entries = Object.entries(data.results);
    const allItems = entries.flatMap(([, v]) => v.items || []);
    if (!allItems.length) {
      statsEl.hidden = true;
      statsEl.replaceChildren();
      return;
    }

    const rows = data.rows || [];
    const commonCount = rows.filter((r) => r.count >= 2).length;
    const promoCount = allItems.filter((it) => it.old_price).length;
    const maxDiff = rows.reduce((mx, r) => Math.max(mx, r.diff || 0), 0);

    const marketStats = entries
      .filter(([, v]) => !v.error && v.items.length)
      .map(([k, v]) => {
        const prices = v.items.map((x) => x.price);
        const avg = prices.reduce((a, b) => a + b, 0) / prices.length;
        const min = Math.min(...prices);
        return { key: k, label: MARKETS.find((m) => m.key === k)?.label || k, avg, min, count: prices.length };
      });
    const maxAvg = Math.max(...marketStats.map((s) => s.avg), 1);

    statsEl.hidden = false;
    statsEl.replaceChildren();

    const head = document.createElement("div");
    head.className = "stats-head";
    const h = document.createElement("h3");
    h.className = "stats-title";
    h.textContent = "📊 Статистика та порівняння середніх цін";
    head.appendChild(h);

    const kpis = document.createElement("div");
    kpis.className = "kpi-grid";
    const kpiData = [
      { label: "Усього знайдено позицій", val: String(allItems.length) },
      { label: "Спільних у 2+ мережах", val: String(commonCount) },
      { label: "Товарів зі знижкою", val: String(promoCount) },
      { label: "Макс. економія на позиції", val: maxDiff > 0 ? fmt(maxDiff) : "—", accent: maxDiff > 0 },
    ];
    kpiData.forEach((k) => {
      const box = document.createElement("div");
      box.className = "kpi" + (k.accent ? " kpi-accent" : "");
      const lb = document.createElement("div");
      lb.className = "kpi-label";
      lb.textContent = k.label;
      const vl = document.createElement("div");
      vl.className = "kpi-val";
      vl.textContent = k.val;
      box.append(lb, vl);
      kpis.appendChild(box);
    });

    const chart = document.createElement("div");
    chart.className = "bar-chart";
    marketStats.forEach((s) => {
      const row = document.createElement("div");
      row.className = "bar-row";

      const lb = document.createElement("div");
      lb.className = "bar-label";
      lb.textContent = s.label;

      const track = document.createElement("div");
      track.className = "bar-track";
      const fill = document.createElement("div");
      fill.className = "bar-fill " + s.key;
      fill.style.width = Math.max(8, Math.round((s.avg / maxAvg) * 100)) + "%";
      track.appendChild(fill);

      const val = document.createElement("div");
      val.className = "bar-val";
      const strong = document.createElement("strong");
      strong.textContent = fmt(s.avg);
      val.append("сер. ", strong, ` · від ${s.min.toFixed(0)}`);

      row.append(lb, track, val);
      chart.appendChild(row);
    });

    statsEl.append(head, kpis, chart);
  }

  // --- ФІЛЬТРАЦІЯ ТА СОРТУВАННЯ РЕЗУЛЬТАТІВ ---
  function rowMatchesFilter(row) {
    const items = Object.values(row.cells);
    if (selectedSizes.size > 0 && !(row.size_keys || []).some((k) => selectedSizes.has(k))) return false;
    if (filterText) {
      const needle = filterText.toLowerCase();
      const hitTitle = row.title.toLowerCase().includes(needle);
      const hitCell = items.some((it) => it.name.toLowerCase().includes(needle));
      if (!hitTitle && !hitCell) return false;
    }
    if (onlyStock && !items.some((it) => it.in_stock)) return false;
    if (onlyPromo && !items.some((it) => it.old_price)) return false;
    return true;
  }

  function getFilteredRows(data) {
    const allRows = data.rows || [];
    let rows = viewMode === "common" ? allRows.filter((r) => r.count >= 2) : [...allRows];
    rows = rows.filter(rowMatchesFilter);

    rows.sort((a, b) => {
      if (sortBy === "price_asc") return a.min - b.min;
      if (sortBy === "price_desc") return b.min - a.min;
      if (sortBy === "diff_desc") return (b.diff || 0) - (a.diff || 0) || b.count - a.count;
      if (sortBy === "name") return a.title.localeCompare(b.title, "uk");
      return (b.count - a.count) || (a.min - b.min);
    });
    return rows;
  }

  function filterItemsList(items) {
    return items
      .filter((it) => {
        if (selectedSizes.size > 0 && !selectedSizes.has(it.size_key)) return false;
        if (filterText && !it.name.toLowerCase().includes(filterText.toLowerCase())) return false;
        if (onlyStock && !it.in_stock) return false;
        if (onlyPromo && !it.old_price) return false;
        return true;
      })
      .slice()
      .sort((a, b) => {
        if (sortBy === "price_desc") return b.price - a.price;
        if (sortBy === "name") return a.name.localeCompare(b.name, "uk");
        return a.price - b.price;
      });
  }

  // --- ДОДАВАННЯ ДО СПИСКУ ПОКУПОК (CRUD: CREATE) ---
  function addFromSearch(title, size, cells) {
    const prices = {};
    let bestPrice = 0;
    MARKETS.forEach((m) => {
      if (cells[m.key] && cells[m.key].price > 0) {
        prices[m.key] = cells[m.key].price;
        if (!bestPrice || cells[m.key].price < bestPrice) bestPrice = cells[m.key].price;
      }
    });
    const fullName = size && !title.toLowerCase().includes(size.toLowerCase()) ? `${title} (${size})` : title;
    const existing = cart.find((it) => it.name.toLowerCase() === fullName.toLowerCase());
    if (existing) {
      existing.qty = Math.min(99, (existing.qty || 1) + 1);
      if (Object.keys(prices).length) existing.prices = prices;
      if (bestPrice) existing.price = bestPrice;
      showToast(`➕ Кількість «${fullName.slice(0, 28)}» збільшено до ${existing.qty}`);
    } else {
      cart.unshift({
        id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
        name: fullName.slice(0, 80),
        qty: 1,
        price: bestPrice,
        prices,
        note: "",
        done: false,
        createdAt: Date.now(),
      });
      showToast(`✅ Додано до списку покупок`);
    }
    saveCart();
  }

  function findRowSize(row) {
    for (const m of MARKETS) {
      const cell = row.cells[m.key];
      if (cell && cell.size) return cell.size;
    }
    return "";
  }

  function renderToolbar(data) {
    const allItemsCount = Object.values(data.results).reduce((s, v) => s + (v.items?.length || 0), 0);
    if (!allItemsCount) {
      toolbarEl.hidden = true;
      toolbarEl.replaceChildren();
      return;
    }

    const keys = Object.keys(data.results);
    const multiMarket = keys.length > 1;
    const rows = data.rows || [];
    const commonCount = rows.filter((r) => r.count >= 2).length;

    toolbarEl.hidden = false;
    toolbarEl.replaceChildren();

    const top = document.createElement("div");
    top.className = "toolbar-top";

    if (multiMarket) {
      const chips = document.createElement("div");
      chips.className = "chips";
      [
        { id: "common", label: `🤝 Спільні (${commonCount})` },
        { id: "all_rows", label: `📋 Усі в таблиці (${rows.length})` },
        { id: "cards", label: "🗂️ По магазинах" },
      ].forEach((m) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip" + (viewMode === m.id ? " active" : "");
        b.textContent = m.label;
        b.addEventListener("click", () => {
          viewMode = m.id;
          render(lastData);
        });
        chips.appendChild(b);
      });
      top.appendChild(chips);
    }

    const legend = document.createElement("div");
    legend.className = "legend";
    const dot = document.createElement("span");
    dot.className = "legend-dot";
    const legText = document.createElement("span");
    legText.textContent = "Червоним виділено найдешевшу ціну";
    legend.append(dot, legText);
    top.appendChild(legend);

    // Контроли фільтрації, сортування та експорту
    const controls = document.createElement("div");
    controls.className = "controls-bar";

    const fInput = document.createElement("input");
    fInput.type = "text";
    fInput.className = "mini-input";
    fInput.placeholder = "🔍 Фільтр за назвою або брендом…";
    fInput.value = filterText;
    fInput.addEventListener("input", () => {
      filterText = fInput.value.trim();
      renderBodyOnly(lastData);
    });

    const sSel = document.createElement("select");
    sSel.className = "mini-select";
    sSel.setAttribute("aria-label", "Сортування");
    const sortOptions = multiMarket
      ? [
          ["matches", "Сортування: за збігами"],
          ["price_asc", "Найдешевші спочатку"],
          ["price_desc", "Найдорожчі спочатку"],
          ["diff_desc", "Найбільша економія"],
          ["name", "За назвою (А–Я)"],
        ]
      : [
          ["price_asc", "Найдешевші спочатку"],
          ["price_desc", "Найдорожчі спочатку"],
          ["name", "За назвою (А–Я)"],
        ];
    sortOptions.forEach(([val, text]) => {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = text;
      if (sortBy === val) opt.selected = true;
      sSel.appendChild(opt);
    });
    sSel.addEventListener("change", () => {
      sortBy = sSel.value;
      renderBodyOnly(lastData);
    });

    const mkCheck = (label, checked, onChange) => {
      const lb = document.createElement("label");
      lb.className = "check-pill";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = checked;
      cb.addEventListener("change", () => onChange(cb.checked));
      lb.append(cb, document.createTextNode(label));
      return lb;
    };

    const expBtn = document.createElement("button");
    expBtn.type = "button";
    expBtn.className = "chip";
    expBtn.textContent = "⬇️ Експорт CSV";
    expBtn.addEventListener("click", () => exportSearchCsv(lastData));

    controls.append(
      fInput,
      sSel,
      mkCheck("🟢 В наявності", onlyStock, (v) => { onlyStock = v; renderBodyOnly(lastData); }),
      mkCheck("🏷️ Зі знижкою", onlyPromo, (v) => { onlyPromo = v; renderBodyOnly(lastData); }),
      expBtn
    );

    toolbarEl.appendChild(top);

    // Чекбокси вибору об'єму / ваги (працюють і для напоїв, і для будь-яких продуктів)
    const sizes = data.sizes || [];
    if (sizes.length > 0) {
      const sBar = document.createElement("div");
      sBar.className = "size-filter-bar";

      const sLabel = document.createElement("span");
      sLabel.className = "size-filter-label";
      sLabel.textContent = "📏 Об'єм / вага (необов'язково):";
      sBar.appendChild(sLabel);

      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.className = "chip chip-mini";
      resetBtn.textContent = "✖ Скинути";
      resetBtn.hidden = selectedSizes.size === 0;

      const pills = [];
      sizes.forEach((sz) => {
        const lb = document.createElement("label");
        const isChecked = selectedSizes.has(sz.key);
        lb.className = "check-pill" + (isChecked ? " active" : "");
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = isChecked;
        cb.addEventListener("change", () => {
          if (cb.checked) selectedSizes.add(sz.key);
          else selectedSizes.delete(sz.key);
          lb.classList.toggle("active", cb.checked);
          resetBtn.hidden = selectedSizes.size === 0;
          renderBodyOnly(lastData);
        });
        const cnt = document.createElement("span");
        cnt.className = "size-count";
        cnt.textContent = `(${sz.count})`;
        lb.append(cb, document.createTextNode(sz.label + " "), cnt);
        sBar.appendChild(lb);
        pills.push({ lb, cb });
      });

      resetBtn.addEventListener("click", () => {
        selectedSizes.clear();
        pills.forEach(({ lb, cb }) => {
          cb.checked = false;
          lb.classList.remove("active");
        });
        resetBtn.hidden = true;
        renderBodyOnly(lastData);
      });
      sBar.appendChild(resetBtn);
      toolbarEl.appendChild(sBar);
    }

    toolbarEl.appendChild(controls);
  }

  function buildCell(it, isBest, diff) {
    const td = document.createElement("td");
    if (!it) {
      td.className = "cell-empty";
      td.textContent = "—";
      return td;
    }
    if (isBest) td.classList.add("cell-best");
    if (!it.in_stock) td.classList.add("cell-out");

    const url = safeUrl(it.url);
    const wrap = document.createElement(url ? "a" : "div");
    wrap.className = "cell-link";
    if (url) {
      wrap.href = url;
      wrap.target = "_blank";
      wrap.rel = "noopener noreferrer";
    }
    wrap.title = it.name;

    const priceLine = document.createElement("div");
    const price = document.createElement("span");
    price.className = "cell-price";
    price.textContent = fmt(it.price);
    priceLine.appendChild(price);

    if (it.old_price) {
      const old = document.createElement("span");
      old.className = "cell-old";
      old.textContent = fmt(it.old_price);
      priceLine.appendChild(old);
    }
    wrap.appendChild(priceLine);

    if (isBest) {
      const badge = document.createElement("div");
      badge.className = "badge-cheap";
      badge.textContent = diff > 0 ? `🔥 дешевше на ${fmt(diff)}` : "🔥 найдешевше";
      wrap.appendChild(badge);
    }

    const sub = document.createElement("div");
    sub.className = "cell-name";
    sub.textContent = it.name + (it.size ? ` · ${it.size}` : "");
    wrap.appendChild(sub);

    td.appendChild(wrap);
    return td;
  }

  function renderTable(data) {
    resultsEl.className = "results";
    const allRows = data.rows || [];
    const rows = getFilteredRows(data);

    if (!rows.length) {
      const card = document.createElement("div");
      card.className = "card";
      card.style.textAlign = "center";
      const msg = document.createElement("p");
      msg.textContent = viewMode === "common" && !filterText && !onlyPromo
        ? "Однакових товарів одночасно у кількох мережах за цим запитом не знайдено."
        : "За обраними фільтрами товарів не знайдено.";
      card.appendChild(msg);
      if (viewMode === "common" && allRows.length) {
        const switchBtn = document.createElement("button");
        switchBtn.type = "button";
        switchBtn.className = "chip active";
        switchBtn.textContent = `📋 Показати всі знайдені (${allRows.length})`;
        switchBtn.addEventListener("click", () => {
          viewMode = "all_rows";
          render(lastData);
        });
        card.appendChild(switchBtn);
      }
      resultsEl.appendChild(card);
      return;
    }

    const card = document.createElement("div");
    card.className = "table-card";
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";

    const table = document.createElement("table");
    table.className = "cmp-table";

    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    const thTitle = document.createElement("th");
    thTitle.className = "col-title";
    thTitle.textContent = "Товар";
    hr.appendChild(thTitle);

    MARKETS.forEach((m) => {
      const th = document.createElement("th");
      th.className = "col-" + m.key;
      const info = data.results[m.key];
      th.appendChild(document.createTextNode(m.label));
      if (info && info.store) {
        const st = document.createElement("span");
        st.className = "th-store";
        st.textContent = info.error ? "⚠️ недоступно" : info.store;
        th.appendChild(st);
      }
      hr.appendChild(th);
    });
    thead.appendChild(hr);

    const tbody = document.createElement("tbody");
    table.append(thead, tbody);
    wrap.appendChild(table);
    card.appendChild(wrap);

    let shown = 0;
    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "more";

    const appendRows = () => {
      rows.slice(shown, shown + ROW_PAGE).forEach((row) => {
        const tr = document.createElement("tr");
        const tdTitle = document.createElement("td");

        const titleEl = document.createElement("div");
        titleEl.className = "row-title";
        titleEl.textContent = row.title;
        const size = findRowSize(row);
        if (size && !row.title.toLowerCase().includes(size.toLowerCase())) {
          const pill = document.createElement("span");
          pill.className = "size-pill";
          pill.textContent = size;
          titleEl.appendChild(pill);
        }

        const meta = document.createElement("div");
        meta.className = "row-meta";
        const spanMeta = document.createElement("span");
        spanMeta.textContent = row.count > 1
          ? `Є у ${row.count} мережах` + (row.diff > 0 ? ` · економія ${fmt(row.diff)}` : "")
          : "Лише в 1 мережі";

        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "btn-add-mini";
        addBtn.textContent = "+ До списку";
        addBtn.addEventListener("click", () => addFromSearch(row.title, size, row.cells));

        meta.append(spanMeta, addBtn);
        tdTitle.append(titleEl, meta);
        tr.appendChild(tdTitle);

        const bestSet = new Set(row.best || []);
        MARKETS.forEach((m) => {
          tr.appendChild(buildCell(row.cells[m.key], bestSet.has(m.key), row.diff || 0));
        });
        tbody.appendChild(tr);
      });

      shown = Math.min(shown + ROW_PAGE, rows.length);
      if (shown >= rows.length) moreBtn.remove();
      else moreBtn.textContent = `➕ Показати ще (${rows.length - shown})`;
    };

    moreBtn.addEventListener("click", appendRows);
    card.appendChild(moreBtn);
    appendRows();
    resultsEl.appendChild(card);
  }

  function itemNode(marketKey, it, isBest) {
    const row = document.createElement("div");
    row.className = "item" + (it.in_stock ? "" : " out") + (isBest ? " best" : "");

    const url = safeUrl(it.url);
    const main = document.createElement(url ? "a" : "div");
    main.className = "item-main";
    if (url) {
      main.href = url;
      main.target = "_blank";
      main.rel = "noopener noreferrer";
    }
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = it.name + (it.size ? ` · ${it.size}` : "");
    const priceRow = document.createElement("div");
    priceRow.className = "price-row";
    const price = document.createElement("span");
    price.className = "price";
    price.textContent = fmt(it.price);
    priceRow.appendChild(price);
    if (it.old_price) {
      const old = document.createElement("span");
      old.className = "old";
      old.textContent = fmt(it.old_price);
      priceRow.appendChild(old);
    }
    if (isBest) {
      const badge = document.createElement("span");
      badge.className = "badge-best";
      badge.textContent = "найдешевше";
      priceRow.appendChild(badge);
    }
    main.append(name, priceRow);

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "btn-add-mini";
    addBtn.textContent = "+";
    addBtn.title = "Додати до списку покупок";
    addBtn.addEventListener("click", () => addFromSearch(it.name, it.size, { [marketKey]: it }));

    row.append(main, addBtn);
    return row;
  }

  function marketNode(key, data, cheapestKey) {
    const box = document.createElement("article");
    box.className = "market " + key;
    const h = document.createElement("h2");
    h.textContent = data.title;
    const st = document.createElement("div");
    st.className = "store";
    st.textContent = data.store;
    box.append(h, st);

    if (data.error) {
      const e = document.createElement("div");
      e.className = "empty";
      e.textContent = "⚠️ Мережа тимчасово недоступна";
      box.appendChild(e);
      return box;
    }

    const items = filterItemsList(data.items || []);
    if (!items.length) {
      const e = document.createElement("div");
      e.className = "empty";
      e.textContent = data.items.length ? "За фільтром порожньо" : "Нічого не знайдено";
      box.appendChild(e);
      return box;
    }

    let shown = 0;
    const list = document.createElement("div");
    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "more";
    const renderMore = () => {
      items.slice(shown, shown + CARD_PAGE).forEach((it, i) => {
        list.appendChild(itemNode(key, it, key === cheapestKey && shown + i === 0));
      });
      shown = Math.min(shown + CARD_PAGE, items.length);
      if (shown >= items.length) moreBtn.remove();
      else moreBtn.textContent = `➕ Показати ще (${items.length - shown})`;
    };
    moreBtn.addEventListener("click", renderMore);
    box.append(list, moreBtn);
    renderMore();
    return box;
  }

  function renderCards(data) {
    resultsEl.className = "results grid";
    let cheapestKey = null;
    let best = Infinity;
    const keys = Object.keys(data.results);
    if (keys.length > 1) {
      Object.entries(data.results).forEach(([k, v]) => {
        const list = filterItemsList(v.items || []);
        if (!v.error && list.length && list[0].price < best) {
          best = list[0].price;
          cheapestKey = k;
        }
      });
    }
    Object.entries(data.results).forEach(([k, v]) => resultsEl.appendChild(marketNode(k, v, cheapestKey)));
  }

  function renderBodyOnly(data) {
    if (!data) return;
    resultsEl.replaceChildren();
    const multiMarket = Object.keys(data.results).length > 1;
    if (!multiMarket || viewMode === "cards") {
      renderCards(data);
    } else {
      renderTable(data);
    }
  }

  function render(data) {
    if (!data) return;
    renderStats(data);
    renderToolbar(data);
    renderBodyOnly(data);
  }

  // --- ПОШУК (ІЗ ВАЛІДАЦІЄЮ) ---
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = qInput.value.trim();
    const loc = locationInput.value.trim();

    let hasErr = false;
    if (q.length < 2) {
      setFieldError(qInput, $("q-error"), "Введіть назву товару (щонайменше 2 символи).");
      hasErr = true;
    } else {
      setFieldError(qInput, $("q-error"), "");
    }

    if (loc && !userCoords && (loc.length < 2 || /^\d+$/.test(loc))) {
      setFieldError(locationInput, $("loc-error"), "Введіть хоча б 2 літери назви вулиці чи району або залиште поле порожнім.");
      hasErr = true;
    } else {
      setFieldError(locationInput, $("loc-error"), "");
    }

    if (hasErr) {
      setStatus("Перевірте заповнення форми вище.", true);
      return;
    }

    const btn = $("submit");
    btn.disabled = true;
    aiHintEl.hidden = true;
    aiHintEl.textContent = "";
    statsEl.hidden = true;
    toolbarEl.hidden = true;
    resultsEl.replaceChildren();
    setStatus("🔎 Шукаю та аналізую запит…");

    try {
      const params = new URLSearchParams({ q, location: loc, market });
      if (userCoords) {
        params.set("lat", String(userCoords.lat));
        params.set("lon", String(userCoords.lon));
      }
      const r = await fetch("/api/search?" + params);
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || "Помилка сервера");
      lastData = data;
      pushHistory(q);

      if (data.ai && data.ai.hint) {
        aiHintEl.textContent = data.ai.hint;
        aiHintEl.hidden = false;
      }

      const rows = data.rows || [];
      const commonCount = rows.filter((row) => row.count >= 2).length;
      const multiMarket = Object.keys(data.results).length > 1;
      viewMode = multiMarket ? (commonCount > 0 ? "common" : "all_rows") : "cards";
      sortBy = multiMarket ? "matches" : "price_asc";
      filterText = "";
      onlyStock = false;
      onlyPromo = false;
      selectedSizes.clear();

      render(data);
      const total = Object.values(data.results).reduce((s, v) => s + v.items.length, 0);
      if (!total) {
        setStatus("Нічого не знайдено. Спробуйте іншу назву.");
      } else if (multiMarket) {
        setStatus(`Знайдено позицій: ${total} · однакових у кількох мережах: ${commonCount}.`);
      } else {
        setStatus(`Знайдено товарів: ${total}. Відсортовано від найдешевших.`);
      }
    } catch (err) {
      setStatus("❌ " + err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  // --- СПИСОК ПОКУПОК (CRUD + LOCALSTORAGE + РОЗРАХУНКИ) ---
  function updateCartBadge() {
    $("cart-badge").textContent = String(cart.length);
  }

  function saveCart() {
    saveLS(LS_CART, cart);
    updateCartBadge();
    if (!$("panel-cart").hidden) renderCart();
  }

  function resetCartForm() {
    $("cart-edit-id").value = "";
    $("cart-form-title").textContent = "➕ Додати товар до списку покупок";
    $("cart-save-btn").textContent = "💾 Зберегти у список";
    $("cart-cancel-edit").hidden = true;
    $("cart-name").value = "";
    $("cart-qty").value = "1";
    $("cart-price").value = "";
    $("cart-note").value = "";
    setFieldError($("cart-name"), $("cart-name-err"), "");
    setFieldError($("cart-qty"), $("cart-qty-err"), "");
    setFieldError($("cart-price"), $("cart-price-err"), "");
  }

  $("cart-name").addEventListener("input", () => setFieldError($("cart-name"), $("cart-name-err"), ""));
  $("cart-qty").addEventListener("input", () => setFieldError($("cart-qty"), $("cart-qty-err"), ""));
  $("cart-price").addEventListener("input", () => setFieldError($("cart-price"), $("cart-price-err"), ""));
  $("cart-cancel-edit").addEventListener("click", resetCartForm);

  $("cart-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const name = $("cart-name").value.trim();
    const qtyRaw = $("cart-qty").value.trim();
    const priceRaw = $("cart-price").value.trim();
    const note = $("cart-note").value.trim();

    let ok = true;
    if (name.length < 2) {
      setFieldError($("cart-name"), $("cart-name-err"), "Введіть назву товару (мінімум 2 символи).");
      ok = false;
    }
    const qty = Number(qtyRaw);
    if (!Number.isInteger(qty) || qty < 1 || qty > 99) {
      setFieldError($("cart-qty"), $("cart-qty-err"), "Кількість має бути цілим числом від 1 до 99.");
      ok = false;
    }
    let price = 0;
    if (priceRaw !== "") {
      price = Number(priceRaw);
      if (Number.isNaN(price) || price < 0 || price > 99999) {
        setFieldError($("cart-price"), $("cart-price-err"), "Введіть коректну ціну від 0 до 99999.");
        ok = false;
      }
    }
    if (!ok) return;

    const editId = $("cart-edit-id").value;
    if (editId) {
      const target = cart.find((x) => x.id === editId);
      if (target) {
        target.name = name;
        target.qty = qty;
        target.price = price;
        target.note = note;
        showToast("✏️ Запис оновлено");
      }
    } else {
      cart.unshift({
        id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
        name,
        qty,
        price,
        prices: {},
        note,
        done: false,
        createdAt: Date.now(),
      });
      showToast("✅ Товар додано до списку");
    }

    resetCartForm();
    saveCart();
  });

  function renderCartSummary() {
    const sumEl = $("cart-summary");
    if (!cart.length) {
      sumEl.hidden = true;
      sumEl.replaceChildren();
      return;
    }

    const totalQty = cart.reduce((s, it) => s + (it.qty || 1), 0);
    const doneCount = cart.filter((it) => it.done).length;

    let optimalSum = 0;
    let maxSum = 0;
    const byMarket = { novus: 0, atb: 0, silpo: 0, fora: 0 };
    const marketHits = { novus: 0, atb: 0, silpo: 0, fora: 0 };

    cart.forEach((it) => {
      const q = it.qty || 1;
      const pMap = it.prices || {};
      const vals = Object.values(pMap).filter((v) => v > 0);
      const low = vals.length ? Math.min(...vals) : (it.price || 0);
      const high = vals.length ? Math.max(...vals) : (it.price || 0);
      optimalSum += low * q;
      maxSum += high * q;

      MARKETS.forEach((m) => {
        if (pMap[m.key] > 0) {
          byMarket[m.key] += pMap[m.key] * q;
          marketHits[m.key] += 1;
        } else if (it.price > 0) {
          byMarket[m.key] += it.price * q;
        }
      });
    });

    const saving = Math.max(0, maxSum - optimalSum);
    sumEl.hidden = false;
    sumEl.replaceChildren();

    const head = document.createElement("div");
    head.className = "stats-head";
    const h = document.createElement("h3");
    h.className = "stats-title";
    h.textContent = "🧮 Розрахунок вартості списку покупок";
    head.appendChild(h);

    const kpis = document.createElement("div");
    kpis.className = "kpi-grid";
    [
      { label: "Позицій / Одиниць", val: `${cart.length} / ${totalQty} шт` },
      { label: "Відмічено купленими", val: `${doneCount} з ${cart.length}` },
      { label: "Оптимальний кошик", val: optimalSum > 0 ? fmt(optimalSum) : "—" },
      { label: "Економія на виборі мереж", val: saving > 0 ? fmt(saving) : "—", accent: saving > 0 },
    ].forEach((k) => {
      const box = document.createElement("div");
      box.className = "kpi" + (k.accent ? " kpi-accent" : "");
      const lb = document.createElement("div");
      lb.className = "kpi-label";
      lb.textContent = k.label;
      const vl = document.createElement("div");
      vl.className = "kpi-val";
      vl.textContent = k.val;
      box.append(lb, vl);
      kpis.appendChild(box);
    });

    const hasMarketBreakdown = Object.values(marketHits).some((c) => c > 0);
    sumEl.append(head, kpis);

    if (hasMarketBreakdown && optimalSum > 0) {
      const maxM = Math.max(...Object.values(byMarket), 1);
      const chart = document.createElement("div");
      chart.className = "bar-chart";
      MARKETS.forEach((m) => {
        const valNum = byMarket[m.key];
        if (!valNum) return;
        const row = document.createElement("div");
        row.className = "bar-row";
        const lb = document.createElement("div");
        lb.className = "bar-label";
        lb.textContent = m.label;
        const track = document.createElement("div");
        track.className = "bar-track";
        const fill = document.createElement("div");
        fill.className = "bar-fill " + m.key;
        fill.style.width = Math.max(10, Math.round((valNum / maxM) * 100)) + "%";
        track.appendChild(fill);
        const val = document.createElement("div");
        val.className = "bar-val";
        const strong = document.createElement("strong");
        strong.textContent = fmt(valNum);
        val.append(strong);
        row.append(lb, track, val);
        chart.appendChild(row);
      });
      sumEl.appendChild(chart);
    }
  }

  function renderCart() {
    renderCartSummary();
    const listEl = $("cart-items");
    listEl.replaceChildren();
    $("cart-footer-actions").hidden = cart.length === 0;

    const activeCount = cart.filter((x) => !x.done).length;
    $("basket-match-wrap").hidden = activeCount === 0;
    if (activeCount > 0) {
      const locText = userCoords
        ? "моя геолокація"
        : (locationInput.value.trim() || "Київ (базові магазини)");
      $("basket-loc-note").textContent = `📍 Магазини підбиратимуться для локації: ${locText}`;
    } else {
      $("basket-results").hidden = true;
      $("basket-status").textContent = "";
    }

    let visible = cart.filter((it) => {
      if (cartFilter === "active" && it.done) return false;
      if (cartFilter === "done" && !it.done) return false;
      if (cartQuery && !it.name.toLowerCase().includes(cartQuery.toLowerCase()) &&
          !(it.note || "").toLowerCase().includes(cartQuery.toLowerCase())) return false;
      return true;
    });

    visible = visible.slice().sort((a, b) => {
      if (cartSort === "name") return a.name.localeCompare(b.name, "uk");
      if (cartSort === "price_asc") return (a.price || 0) - (b.price || 0);
      if (cartSort === "price_desc") return (b.price || 0) - (a.price || 0);
      return (b.createdAt || 0) - (a.createdAt || 0);
    });

    if (!visible.length) {
      const empty = document.createElement("div");
      empty.className = "cart-empty";
      empty.textContent = cart.length
        ? "За цим фільтром записів немає."
        : "Список покупок порожній. Додайте товар вручну вище або кнопкою «+ До списку» у результатах пошуку.";
      listEl.appendChild(empty);
      return;
    }

    visible.forEach((it) => {
      const row = document.createElement("div");
      row.className = "cart-row" + (it.done ? " done" : "");

      const left = document.createElement("div");
      left.className = "cart-left";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "cart-check";
      cb.checked = !!it.done;
      cb.setAttribute("aria-label", "Позначити купленим");
      cb.addEventListener("change", () => {
        it.done = cb.checked;
        saveCart();
      });

      const info = document.createElement("div");
      const title = document.createElement("div");
      title.className = "cart-row-title";
      title.textContent = it.name;
      info.appendChild(title);

      if (it.note) {
        const note = document.createElement("div");
        note.className = "cart-row-note";
        note.textContent = "📌 " + it.note;
        info.appendChild(note);
      }

      const pEntries = Object.entries(it.prices || {}).filter(([, p]) => p > 0);
      if (pEntries.length) {
        const low = Math.min(...pEntries.map(([, p]) => p));
        const pBox = document.createElement("div");
        pBox.className = "cart-row-prices";
        MARKETS.forEach((m) => {
          const val = (it.prices || {})[m.key];
          if (!val) return;
          const tag = document.createElement("span");
          tag.className = "price-tag" + (pEntries.length > 1 && val === low ? " best" : "");
          tag.textContent = `${m.short}: ${val.toFixed(2)}`;
          pBox.appendChild(tag);
        });
        info.appendChild(pBox);
      }

      left.append(cb, info);

      const right = document.createElement("div");
      right.className = "cart-right";

      const stepper = document.createElement("div");
      stepper.className = "qty-stepper";
      const minus = document.createElement("button");
      minus.type = "button";
      minus.textContent = "−";
      minus.title = "Зменшити";
      minus.addEventListener("click", () => {
        if ((it.qty || 1) > 1) {
          it.qty -= 1;
          saveCart();
        }
      });
      const qSpan = document.createElement("span");
      qSpan.textContent = String(it.qty || 1);
      const plus = document.createElement("button");
      plus.type = "button";
      plus.textContent = "+";
      plus.title = "Збільшити";
      plus.addEventListener("click", () => {
        it.qty = Math.min(99, (it.qty || 1) + 1);
        saveCart();
      });
      stepper.append(minus, qSpan, plus);

      const lineSum = document.createElement("div");
      lineSum.className = "cart-line-total";
      const unitPrice = it.price || 0;
      lineSum.textContent = unitPrice > 0 ? fmt(unitPrice * (it.qty || 1)) : "—";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "icon-btn";
      editBtn.textContent = "✏️";
      editBtn.title = "Редагувати";
      editBtn.addEventListener("click", () => {
        $("cart-edit-id").value = it.id;
        $("cart-form-title").textContent = "✏️ Редагувати запис";
        $("cart-save-btn").textContent = "💾 Зберегти зміни";
        $("cart-cancel-edit").hidden = false;
        $("cart-name").value = it.name;
        $("cart-qty").value = String(it.qty || 1);
        $("cart-price").value = it.price > 0 ? String(it.price) : "";
        $("cart-note").value = it.note || "";
        window.scrollTo({ top: 0, behavior: "smooth" });
        $("cart-name").focus();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-btn del";
      delBtn.textContent = "🗑️";
      delBtn.title = "Видалити";
      delBtn.addEventListener("click", () => {
        if ($("cart-edit-id").value === it.id) resetCartForm();
        cart = cart.filter((x) => x.id !== it.id);
        saveCart();
        showToast("🗑️ Запис видалено");
      });

      right.append(stepper, lineSum, editBtn, delBtn);
      row.append(left, right);
      listEl.appendChild(row);
    });
  }

  $("cart-filter-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    cartFilter = btn.dataset.cfilter;
    $("cart-filter-chips").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === btn));
    renderCart();
  });
  $("cart-search").addEventListener("input", () => {
    cartQuery = $("cart-search").value.trim();
    renderCart();
  });
  $("cart-sort").addEventListener("change", () => {
    cartSort = $("cart-sort").value;
    renderCart();
  });
  $("cart-clear-done").addEventListener("click", () => {
    const before = cart.length;
    cart = cart.filter((x) => !x.done);
    if (cart.length !== before) {
      saveCart();
      showToast("🧹 Куплені позиції видалено");
    }
  });
  $("cart-clear-all").addEventListener("click", () => {
    if (!cart.length) return;
    if (confirm("Видалити всі товари зі списку покупок?")) {
      cart = [];
      resetCartForm();
      saveCart();
      showToast("🗑️ Список очищено");
    }
  });
  $("cart-export-csv").addEventListener("click", () => {
    if (!cart.length) return;
    const header = ["Назва", "Кількість", "Ціна (грн)", "Сума (грн)", "Статус", "Примітка"];
    const body = cart.map((it) => [
      it.name,
      it.qty || 1,
      (it.price || 0).toFixed(2),
      ((it.price || 0) * (it.qty || 1)).toFixed(2),
      it.done ? "Куплено" : "Потрібно купити",
      it.note || "",
    ]);
    downloadCsv("marketprice_shopping_list.csv", [header, ...body]);
  });

  // --- ПІДБІР УСЬОГО СПИСКУ ПО МАГАЗИНАХ ЗА БЮДЖЕТОМ ---
  function calcMarketLiveTotal(mKey) {
    if (!basketData) return { sum: 0, pickedCount: 0, totalItems: 0 };
    const picks = basketPicks[mKey] || {};
    let sum = 0;
    let pickedCount = 0;
    basketData.items.forEach((ev) => {
      const fit = (ev.by_market[mKey] && ev.by_market[mKey].fitting) || [];
      const idx = picks[ev.id] ?? 0;
      const chosen = fit[idx];
      if (chosen) {
        sum += Number(chosen.price || 0) * (ev.qty || 1);
        pickedCount += 1;
      }
    });
    return { sum: Math.round(sum * 100) / 100, pickedCount, totalItems: basketData.items.length };
  }

  function renderBasketResults() {
    const resEl = $("basket-results");
    if (!basketData) {
      resEl.hidden = true;
      resEl.replaceChildren();
      return;
    }
    resEl.hidden = false;
    resEl.replaceChildren();

    const cards = document.createElement("div");
    cards.className = "basket-cards";

    (basketData.ranked_markets || []).forEach((mKey) => {
      const s = basketData.summary[mKey];
      const live = calcMarketLiveTotal(mKey);
      const isBest = mKey === basketData.best_market;
      const isSel = mKey === selectedBasketMarket;

      const card = document.createElement("button");
      card.type = "button";
      card.className = `basket-store-card ${mKey}` + (isBest ? " best" : "") + (isSel ? " selected" : "");
      card.addEventListener("click", () => {
        selectedBasketMarket = mKey;
        renderBasketResults();
      });

      const head = document.createElement("div");
      head.className = "bsc-head";
      const title = document.createElement("span");
      title.className = "bsc-title";
      title.textContent = MARKETS.find((m) => m.key === mKey)?.label || s.title;
      head.appendChild(title);
      if (isBest) {
        const badge = document.createElement("span");
        badge.className = "badge-cheap";
        badge.textContent = "🔥 Найдешевше";
        head.appendChild(badge);
      }

      const st = document.createElement("div");
      st.className = "bsc-store";
      st.textContent = s.store;

      const price = document.createElement("div");
      price.className = "bsc-price";
      price.textContent = live.pickedCount > 0 ? fmt(live.sum) : "Немає у бюджеті";

      const meta = document.createElement("div");
      meta.className = "bsc-meta";
      let metaStr = `${live.pickedCount} з ${live.totalItems} у межах бюджету`;
      if (basketData.total_budget > 0 && live.pickedCount === live.totalItems && live.sum <= basketData.total_budget) {
        metaStr += ` · економія ${fmt(basketData.total_budget - live.sum)}`;
      }
      meta.textContent = metaStr;

      const cta = document.createElement("div");
      cta.className = "bsc-cta";
      cta.textContent = isSel ? "✓ Обрано (товари нижче)" : "Обрати магазин →";

      card.append(head, st, price, meta, cta);
      cards.appendChild(card);
    });
    resEl.appendChild(cards);

    // Детальний підбір товарів у вибраному магазині
    if (!selectedBasketMarket || !basketData.summary[selectedBasketMarket]) return;
    const mKey = selectedBasketMarket;
    const sInfo = basketData.summary[mKey];
    const live = calcMarketLiveTotal(mKey);

    const drill = document.createElement("div");
    drill.className = "card";

    const dHead = document.createElement("div");
    dHead.className = "drill-head";
    const dTitle = document.createElement("div");
    const h3 = document.createElement("h3");
    h3.className = "stats-title";
    h3.textContent = `🏬 Можливі товари у магазині: ${sInfo.store}`;
    dTitle.appendChild(h3);

    const dTotal = document.createElement("div");
    dTotal.className = "drill-total";
    dTotal.textContent = live.pickedCount > 0
      ? `Разом: ${fmt(live.sum)} (${live.pickedCount}/${live.totalItems})`
      : "Немає підходящих";
    dHead.append(dTitle, dTotal);
    drill.appendChild(dHead);

    basketData.items.forEach((ev, idx) => {
      const itemWrap = document.createElement("div");
      itemWrap.className = "drill-item";

      const itHead = document.createElement("div");
      itHead.className = "drill-item-title";
      itHead.textContent = `${idx + 1}. ${ev.name}` + (ev.qty > 1 ? ` × ${ev.qty} шт` : "");
      if (ev.max_price > 0) {
        const bSpan = document.createElement("span");
        bSpan.className = "drill-budget";
        bSpan.textContent = `(бюджет до ${fmt(ev.max_price)} за шт)`;
        itHead.appendChild(bSpan);
      }
      itemWrap.appendChild(itHead);

      const cell = ev.by_market[mKey] || { fitting: [], cheapest_over: null };
      const fit = cell.fitting || [];

      if (!fit.length) {
        const miss = document.createElement("div");
        miss.className = "drill-miss";
        miss.textContent = ev.max_price > 0
          ? `У цьому магазині не знайдено товарів до ${fmt(ev.max_price)}.`
          : "У цьому магазині цей товар не знайдено.";
        if (cell.cheapest_over) {
          miss.textContent += ` Найближчий варіант: «${cell.cheapest_over.name}» за ${fmt(cell.cheapest_over.price)}.`;
        }
        itemWrap.appendChild(miss);
      } else {
        const vList = document.createElement("div");
        vList.className = "variant-list";
        const curIdx = (basketPicks[mKey] && basketPicks[mKey][ev.id]) ?? 0;

        fit.forEach((variant, vIdx) => {
          const vRow = document.createElement("div");
          vRow.className = "variant-row" + (vIdx === curIdx ? " chosen" : "");
          vRow.addEventListener("click", () => {
            if (!basketPicks[mKey]) basketPicks[mKey] = {};
            basketPicks[mKey][ev.id] = vIdx;
            renderBasketResults();
          });

          const vInfo = document.createElement("div");
          vInfo.className = "variant-info";
          const vName = document.createElement("div");
          vName.className = "variant-name";
          vName.textContent = (vIdx === curIdx ? "✓ " : "") + variant.name + (variant.size ? ` · ${variant.size}` : "");
          vInfo.appendChild(vName);

          const vRight = document.createElement("div");
          vRight.className = "variant-right";
          const vPrice = document.createElement("span");
          vPrice.className = "variant-price";
          vPrice.textContent = fmt(variant.price);
          vRight.appendChild(vPrice);

          if (variant.old_price) {
            const vOld = document.createElement("span");
            vOld.className = "cell-old";
            vOld.textContent = fmt(variant.old_price);
            vRight.appendChild(vOld);
          }

          const url = safeUrl(variant.url);
          if (url) {
            const link = document.createElement("a");
            link.className = "variant-link";
            link.href = url;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            link.textContent = "↗";
            link.title = "Відкрити товар на сайті магазину";
            link.addEventListener("click", (e) => e.stopPropagation());
            vRight.appendChild(link);
          }

          vRow.append(vInfo, vRight);
          vList.appendChild(vRow);
        });
        itemWrap.appendChild(vList);
      }
      drill.appendChild(itemWrap);
    });

    resEl.appendChild(drill);
  }

  $("basket-match-btn").addEventListener("click", async () => {
    const active = cart.filter((x) => !x.done);
    if (!active.length) return;
    if (active.length > 15) {
      showToast("⚠️ Для підбору беремо перші 15 не куплених товарів");
    }

    const btn = $("basket-match-btn");
    const statusElB = $("basket-status");
    btn.disabled = true;
    statusElB.classList.remove("error");
    statusElB.textContent = "🔎 Шукаю всі товари зі списку у Novus, АТБ, Сільпо та Фора…";
    $("basket-results").hidden = true;

    try {
      const payload = {
        location: locationInput.value.trim(),
        lat: userCoords ? userCoords.lat : null,
        lon: userCoords ? userCoords.lon : null,
        items: active.slice(0, 15).map((it) => ({
          id: it.id,
          name: it.name,
          qty: it.qty || 1,
          max_price: it.price || 0,
        })),
      };
      const r = await fetch("/api/basket", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || "Помилка підбору кошика");

      basketData = data;
      selectedBasketMarket = data.best_market || (data.ranked_markets && data.ranked_markets[0]) || "novus";
      basketPicks = {};
      MARKETS.forEach((m) => {
        basketPicks[m.key] = {};
        data.items.forEach((ev) => {
          basketPicks[m.key][ev.id] = 0;
        });
      });

      const bestInfo = data.best_market ? data.summary[data.best_market] : null;
      statusElB.textContent = bestInfo
        ? `✅ Найдешевше зібрати кошик у «${bestInfo.title}» (${fmt(bestInfo.total_in_budget)}). Натисніть на будь-який магазин нижче, щоб переглянути варіанти:`
        : "Підбір завершено. Натисніть на магазин для перегляду товарів:";
      renderBasketResults();
    } catch (err) {
      statusElB.classList.add("error");
      statusElB.textContent = "❌ " + err.message;
    } finally {
      btn.disabled = false;
    }
  });

  // --- ВІЗУАЛЬНИЙ КАТАЛОГ ТОВАРІВ (Стиль АТБ для 4 мереж) ---
  function getCatalogLocKey() {
    if (userCoords) return `geo:${userCoords.lat.toFixed(4)},${userCoords.lon.toFixed(4)}`;
    return "loc:" + locationInput.value.trim().toLowerCase();
  }

  function ensureCatalogLoaded() {
    const curKey = getCatalogLocKey();
    if (!catalogData || catalogLocKey !== curKey) {
      loadCatalog(catalogCategory);
    }
  }

  function setCatalogStatus(text, isError = false) {
    const el = $("catalog-status");
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("error", isError);
  }

  function renderCatalogCats(categories) {
    const wrap = $("catalog-cats");
    if (!wrap || !Array.isArray(categories)) return;
    wrap.replaceChildren();
    categories.forEach((cat) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (cat.id === catalogCategory ? " active" : "");
      btn.textContent = cat.title;
      btn.addEventListener("click", () => {
        if (catalogCategory === cat.id && catalogData && catalogLocKey === getCatalogLocKey()) return;
        catalogCategory = cat.id;
        loadCatalog(cat.id);
      });
      wrap.appendChild(btn);
    });
  }

  function renderCatalogStoresInfo(stores) {
    const el = $("catalog-stores-info");
    if (!el || !stores) return;
    const parts = MARKETS.map((m) => {
      const s = stores[m.key];
      return s ? `${m.short}: ${s.name}` : "";
    }).filter(Boolean);
    const prefix = userCoords ? "📍 Обрана точка на карті/гео" : (locationInput.value.trim() ? `📍 ${locationInput.value.trim()}` : "📍 Київ (за замовчуванням)");
    el.textContent = `${prefix} · ${parts.join(" · ")}`;
  }

  function getFilteredCatalogRows() {
    if (!catalogData || !Array.isArray(catalogData.rows)) return [];
    const q = ($("catalog-search")?.value || "").trim().toLowerCase();
    const onlyCommon = Boolean($("catalog-only-common")?.checked);
    const onlyPromo = Boolean($("catalog-only-promo")?.checked);
    const sortMode = $("catalog-sort")?.value || "matches";

    const list = catalogData.rows.filter((r) => {
      if (onlyCommon && r.count < 2) return false;
      if (onlyPromo && !Object.values(r.cells || {}).some((c) => c && c.old_price && c.old_price > c.price)) {
        return false;
      }
      if (q) {
        const titles = [r.title, ...Object.values(r.cells || {}).map((c) => c.name || "")].join(" ").toLowerCase();
        if (!titles.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      if (sortMode === "price_asc") return a.min - b.min;
      if (sortMode === "diff_desc") return (b.diff - a.diff) || (b.count - a.count) || (a.min - b.min);
      if (sortMode === "name") return a.title.localeCompare(b.title, "uk");
      return (b.count - a.count) || (b.diff - a.diff) || (a.min - b.min);
    });
    return list;
  }

  function buildCatalogCard(row) {
    const card = document.createElement("article");
    const isCommon = row.count > 1 && Array.isArray(row.best) && row.best.length > 0;
    card.className = "cat-card" + (isCommon ? " has-common" : "");

    const cells = row.cells || {};
    const hasSale = Object.values(cells).some((c) => c && c.old_price && c.old_price > c.price);

    if (isCommon || hasSale) {
      const badges = document.createElement("div");
      badges.className = "cat-badges";
      if (isCommon) {
        const b = document.createElement("span");
        b.className = "cat-badge-best";
        const bestLabel = row.best
          .map((k) => MARKETS.find((m) => m.key === k)?.short || k)
          .join(" / ");
        b.textContent = row.diff > 0
          ? `🔥 Дешевше: ${bestLabel} (-${Number(row.diff).toFixed(0)} грн)`
          : `⚖️ Однакова ціна`;
        badges.appendChild(b);
      }
      if (hasSale) {
        const s = document.createElement("span");
        s.className = "cat-badge-sale";
        s.textContent = "Акція";
        badges.appendChild(s);
      }
      card.appendChild(badges);
    }

    const imgWrap = document.createElement("div");
    imgWrap.className = "cat-img-wrap";
    const imgUrl = safeUrl(row.image);
    if (imgUrl) {
      const img = document.createElement("img");
      img.className = "cat-img";
      img.src = imgUrl;
      img.alt = row.title;
      img.loading = "lazy";
      img.addEventListener("error", () => {
        const ph = document.createElement("span");
        ph.className = "cat-img-fallback";
        ph.textContent = "🛒";
        imgWrap.replaceChildren(ph);
      }, { once: true });
      imgWrap.appendChild(img);
    } else {
      const ph = document.createElement("span");
      ph.className = "cat-img-fallback";
      ph.textContent = "🛒";
      imgWrap.appendChild(ph);
    }
    card.appendChild(imgWrap);

    const title = document.createElement("div");
    title.className = "cat-title";
    title.textContent = row.title;
    title.title = row.title;
    card.appendChild(title);

    const meta = document.createElement("div");
    meta.className = "cat-meta";
    const sizeText = Object.values(cells).map((c) => c.size_label || c.size || "").find(Boolean) || "";
    meta.textContent = row.count > 1
      ? `${sizeText ? sizeText + " · " : ""}У ${row.count} мережах`
      : sizeText;
    card.appendChild(meta);

    const pricesBox = document.createElement("div");
    pricesBox.className = "cat-prices";

    const entries = MARKETS
      .filter((m) => cells[m.key] && cells[m.key].price > 0)
      .map((m) => ({ market: m, cell: cells[m.key] }))
      .sort((a, b) => a.cell.price - b.cell.price);

    entries.forEach(({ market: m, cell }) => {
      const isBest = isCommon && row.best.includes(m.key);
      const href = safeUrl(cell.url);
      const rowEl = document.createElement(href ? "a" : "div");
      rowEl.className = "cat-price-row" + (isBest ? " best" : "");
      if (href) {
        rowEl.href = href;
        rowEl.target = "_blank";
        rowEl.rel = "noopener noreferrer";
        rowEl.title = `Відкрити «${cell.name || row.title}» у ${m.short}`;
      }

      const nameSpan = document.createElement("span");
      nameSpan.className = "cat-store-name";
      nameSpan.textContent = m.label;

      const rightSpan = document.createElement("span");
      rightSpan.className = "cat-price-right";
      if (cell.old_price && cell.old_price > cell.price) {
        const oldS = document.createElement("span");
        oldS.className = "cat-price-old";
        oldS.textContent = Number(cell.old_price).toFixed(2);
        rightSpan.appendChild(oldS);
      }
      const valS = document.createElement("span");
      valS.className = "cat-price-val";
      valS.textContent = fmt(cell.price);
      rightSpan.appendChild(valS);

      if (href) {
        const ext = document.createElement("span");
        ext.className = "cat-price-ext";
        ext.textContent = "↗";
        rightSpan.appendChild(ext);
      }

      rowEl.append(nameSpan, rightSpan);
      pricesBox.appendChild(rowEl);
    });
    card.appendChild(pricesBox);

    const actions = document.createElement("div");
    actions.className = "cat-actions";
    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "cat-add-btn";
    addBtn.textContent = "+ До списку покупок";
    addBtn.addEventListener("click", () => addFromSearch(row.title, sizeText, cells));
    actions.appendChild(addBtn);
    card.appendChild(actions);

    return card;
  }

  function renderCatalog() {
    const grid = $("catalog-grid");
    const moreWrap = $("catalog-more-wrap");
    const moreBtn = $("catalog-more-btn");
    if (!grid) return;
    grid.replaceChildren();

    if (!catalogData) {
      if (moreWrap) moreWrap.hidden = true;
      return;
    }

    const filtered = getFilteredCatalogRows();
    const commonCount = filtered.filter((r) => r.count > 1).length;
    setCatalogStatus(`Знайдено ${filtered.length} позицій у категорії «${catalogData.category.title}» (спільних для 2+ мереж: ${commonCount})`);

    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.style.gridColumn = "1 / -1";
      empty.textContent = "Нічого не знайдено за вибраними фільтрами";
      grid.appendChild(empty);
      if (moreWrap) moreWrap.hidden = true;
      return;
    }

    filtered.slice(0, catalogVisible).forEach((row) => {
      grid.appendChild(buildCatalogCard(row));
    });

    if (moreWrap && moreBtn) {
      const rem = filtered.length - catalogVisible;
      moreWrap.hidden = rem <= 0;
      if (rem > 0) moreBtn.textContent = `➕ Показати ще (${rem})`;
    }
  }

  async function loadCatalog(catId) {
    if (catalogLoading) return;
    catalogLoading = true;
    catalogCategory = catId || catalogCategory || "all";
    catalogVisible = CATALOG_PAGE;
    const grid = $("catalog-grid");
    const moreWrap = $("catalog-more-wrap");
    if (grid) grid.replaceChildren();
    if (moreWrap) moreWrap.hidden = true;
    setCatalogStatus("Завантажуємо товари та фото з 4 мереж…");

    const params = new URLSearchParams({ category: catalogCategory });
    if (userCoords) {
      params.set("lat", String(userCoords.lat));
      params.set("lon", String(userCoords.lon));
    } else if (locationInput.value.trim()) {
      params.set("location", locationInput.value.trim());
    }

    try {
      const r = await fetch(`/api/catalog?${params.toString()}`);
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || "Помилка завантаження каталогу");
      catalogData = data;
      catalogLocKey = getCatalogLocKey();
      renderCatalogCats(data.categories);
      renderCatalogStoresInfo(data.stores);
      renderCatalog();
    } catch (err) {
      setCatalogStatus(err.message || "Не вдалося завантажити каталог", true);
    } finally {
      catalogLoading = false;
    }
  }

  if ($("catalog-search")) {
    $("catalog-search").addEventListener("input", () => {
      catalogVisible = CATALOG_PAGE;
      renderCatalog();
    });
  }
  if ($("catalog-only-common")) {
    $("catalog-only-common").addEventListener("change", () => {
      catalogVisible = CATALOG_PAGE;
      renderCatalog();
    });
  }
  if ($("catalog-only-promo")) {
    $("catalog-only-promo").addEventListener("change", () => {
      catalogVisible = CATALOG_PAGE;
      renderCatalog();
    });
  }
  if ($("catalog-sort")) {
    $("catalog-sort").addEventListener("change", () => {
      catalogVisible = CATALOG_PAGE;
      renderCatalog();
    });
  }
  if ($("catalog-more-btn")) {
    $("catalog-more-btn").addEventListener("click", () => {
      catalogVisible += CATALOG_PAGE;
      renderCatalog();
    });
  }

  // --- ТЕМА (СВІТЛА / ТЕМНА) ---
  const themeBtn = $("theme-btn");
  function syncThemeBtn() {
    if (!themeBtn) return;
    const isDark = document.documentElement.dataset.theme === "dark";
    themeBtn.textContent = isDark ? "☀️ Світла" : "🌙 Темна";
  }
  syncThemeBtn();
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      if (next === "dark") document.documentElement.dataset.theme = "dark";
      else delete document.documentElement.dataset.theme;
      try { localStorage.setItem("marketprice_theme", next); } catch {}
      syncThemeBtn();
    });
  }

  // --- ІНІЦІАЛІЗАЦІЯ ТА PWA ---
  updateCartBadge();
  renderHistory();
  loadZones();
  if (prefs.activeTab === "cart") switchTab("cart");
  else if (prefs.activeTab === "catalog") switchTab("catalog");

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  let deferredPrompt = null;
  const installBtn = $("install-btn");
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    if (installBtn) installBtn.hidden = false;
  });
  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      if (!deferredPrompt) return;
      deferredPrompt.prompt();
      const res = await deferredPrompt.userChoice;
      if (res && res.outcome === "accepted") installBtn.hidden = true;
      deferredPrompt = null;
    });
  }
  window.addEventListener("appinstalled", () => {
    if (installBtn) installBtn.hidden = true;
    deferredPrompt = null;
  });
})();
