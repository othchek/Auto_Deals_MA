(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const BOOT = window.AUTODEALS || {};
  const PRICE_FLOOR = BOOT.priceFloor ?? 5000;

  const KIND_LABELS = {
    not_interested: "Not interested",
    rental: "Rentals & services",
    not_a_car: "Motorcycles & trucks",
    damaged: "Damaged / for parts",
    stale: "No longer listed",
  };
  const KIND_NOTES = {
    not_interested: "Cars you dismissed. Click the crossed eye on a card to bring it back.",
    rental: "Rental, chauffeur or service ads, not cars for sale.",
    not_a_car: "Motorcycles, scooters, quads, trucks and trailers that slipped past the car filter.",
    damaged: "Wrecks, accident-damaged cars and cars sold for parts.",
    stale: "Not seen in the last 3 successful scrapes of their city. Probably sold or removed.",
  };
  const FUEL_LABELS = { diesel: "Diesel", gasoline: "Petrol", hybrid: "Hybrid", electric: "Electric", lpg: "LPG", other: "Other fuel" };
  const GEAR_LABELS = { manual: "Manual", automatic: "Automatic" };
  const SORT_NOTES = {
    newest: "newest first", price_asc: "cheapest first", price_desc: "most expensive first",
    mileage_asc: "lowest mileage first", year_desc: "most recent year first",
  };
  const SOURCES = ["avito", "facebook"];
  const SOURCE_LABELS = { avito: "Avito", facebook: "Marketplace" };
  const SORTS = BOOT.sorts || Object.keys(SORT_NOTES);

  // ---- state <-> URL ----
  const FILTERS = ["brand", "model", "min_year", "max_year", "min_price", "max_price", "max_mileage", "city", "fuel", "transmission"];
  const DEFAULTS = { sort: "newest", show: "visible" };
  const state = {};
  function readUrl() {
    const q = new URLSearchParams(location.search);
    for (const f of FILTERS) state[f] = q.get(f) ?? "";
    const src = q.getAll("source").filter((s) => SOURCES.includes(s));
    state.source = src.length ? src : [...SOURCES];
    state.sort = SORTS.includes(q.get("sort")) ? q.get("sort") : DEFAULTS.sort;
    state.show = KIND_LABELS[q.get("show")] ? q.get("show") : DEFAULTS.show;
    state.favourites = q.get("favourites") === "1";
    state.drops = q.get("drops") === "1";
  }
  function query({ forApi }) {
    const q = new URLSearchParams();
    for (const f of FILTERS) if (state[f]) q.set(f, state[f]);
    if (state.source.length !== SOURCES.length) for (const s of state.source) q.append("source", s);
    if (state.sort !== DEFAULTS.sort) q.set("sort", state.sort);
    if (state.show !== DEFAULTS.show) q.set("show", state.show);
    if (state.favourites) q.set("favourites", forApi ? "true" : "1");
    if (state.drops && !forApi) q.set("drops", "1");
    return q;
  }
  function writeUrl() {
    const s = query({ forApi: false }).toString();
    history.replaceState(null, "", s ? `?${s}` : location.pathname);
  }
  const activeFilterCount = () =>
    FILTERS.filter((f) => f !== "model" && state[f]).length + (state.source.length !== SOURCES.length ? 1 : 0);

  // ---- formatting ----
  const nf = new Intl.NumberFormat("fr-FR");
  const fmt = (n) => nf.format(n).replace(/ | /g, " ");
  const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  function ago(iso) {
    if (!iso) return "";
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "just now";
    const steps = [[3600, "minute", 60], [86400, "hour", 3600], [604800, "day", 86400], [2629800, "week", 604800], [31557600, "month", 2629800], [Infinity, "year", 31557600]];
    for (const [lim, unit, div] of steps) if (s < lim) return rtf.format(-Math.floor(s / div), unit);
    return "";
  }

  // ---- filter form ----
  const form = $("#filters");
  let facets = { brands: {}, models: {}, cities: [], hidden: {}, total: 0 };

  function fillSelect(sel, placeholder, values, current, label = (v) => v) {
    const opts = [new Option(placeholder, "")];
    const list = [...values];
    if (current && !list.includes(current)) list.push(current);  // keep a URL value that has no cars right now
    for (const v of list) opts.push(new Option(label(v), v));
    sel.replaceChildren(...opts);
    sel.value = current || "";
  }
  function syncSelects() {
    const brands = Object.keys(facets.brands || {});
    fillSelect(form.elements.brand, "Any brand", brands, state.brand, (b) => facets.brands[b] ? `${b} (${facets.brands[b]})` : b);
    const models = state.brand ? (facets.models?.[state.brand] || []) : [];
    fillSelect(form.elements.model, "Any model", models, state.model);
    form.elements.model.disabled = !state.brand;
    fillSelect(form.elements.city, "Any city", facets.cities || [], state.city);
  }
  function syncForm() {
    for (const name of ["min_year", "max_year", "min_price", "max_price", "max_mileage"]) {
      if (document.activeElement !== form.elements[name]) form.elements[name].value = state[name] || "";
    }
    form.elements.fuel.value = state.fuel || "";
    form.elements.sort.value = state.sort;
    for (const seg of $$(".segmented", form)) {
      const v = state[seg.dataset.name] ?? "";
      for (const b of $$("button", seg)) b.setAttribute("aria-checked", String(b.dataset.value === v));
    }
    for (const b of $$('[data-name="source"] .pill')) b.setAttribute("aria-pressed", String(state.source.includes(b.dataset.value)));
    syncSelects();
    const n = activeFilterCount();
    $("#filter-count").hidden = n === 0;
    $("#filter-count").textContent = n;
  }

  let debounceT;
  function changed({ debounce = false } = {}) {
    writeUrl();
    syncForm();
    clearTimeout(debounceT);
    if (debounce) debounceT = setTimeout(load, 300);
    else load();
  }

  for (const name of ["min_year", "max_year", "min_price", "max_price", "max_mileage"]) {
    form.elements[name].addEventListener("input", (e) => { state[name] = e.target.value.trim(); changed({ debounce: true }); });
  }
  form.elements.brand.addEventListener("change", (e) => { state.brand = e.target.value; state.model = ""; changed(); });
  for (const name of ["model", "city", "fuel", "sort"]) {
    form.elements[name].addEventListener("change", (e) => { state[name] = e.target.value; changed(); });
  }
  for (const seg of $$(".segmented", form)) {
    seg.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      state[seg.dataset.name] = b.dataset.value;
      changed();
    });
  }
  $('[data-name="source"]').addEventListener("click", (e) => {
    const b = e.target.closest(".pill");
    if (!b) return;
    const set = new Set(state.source);
    set.has(b.dataset.value) ? set.delete(b.dataset.value) : set.add(b.dataset.value);
    if (set.size === 0) { toast("Keep at least one site"); return; }
    state.source = SOURCES.filter((s) => set.has(s));
    changed();
  });
  form.addEventListener("submit", (e) => e.preventDefault());
  function resetFilters() {
    for (const f of FILTERS) state[f] = "";
    state.source = [...SOURCES];
    state.sort = DEFAULTS.sort;
    changed();
  }
  $("#reset").addEventListener("click", resetFilters);
  $("#empty-reset").addEventListener("click", resetFilters);
  $("#back-to-visible").addEventListener("click", () => { state.show = "visible"; state.favourites = false; changed(); });

  $("#nav-all").addEventListener("click", () => {
    state.show = "visible"; state.favourites = false; state.drops = false;
    changed();
    closeDrawer();
  });
  $("#nav-drops").addEventListener("click", () => {
    if (state.show !== "visible" || state.favourites) {
      state.show = "visible"; state.favourites = false; state.drops = true;
      changed();
    } else {
      state.drops = !state.drops;
      writeUrl();
      if (lastData) render(lastData);
    }
    closeDrawer();
  });
  $("#nav-favs").addEventListener("click", () => {
    state.favourites = !state.favourites;
    if (state.favourites) state.show = "visible";
    changed();
    closeDrawer();
  });
  $("#drops-chip").addEventListener("click", () => {
    state.drops = !state.drops;
    writeUrl();
    if (lastData) render(lastData);
  });
  const filtersToggle = $("#filters-toggle");
  filtersToggle.addEventListener("click", () => {
    const open = !document.body.classList.contains("filters-open");
    document.body.classList.toggle("filters-open", open);
    filtersToggle.setAttribute("aria-expanded", String(open));
  });

  // ---- loading ----
  const grid = $("#grid");
  const tpl = $("#card-tpl");
  let reqSeq = 0;
  let lastData = null;

  function skeletons(n = 8) {
    grid.replaceChildren(...Array.from({ length: n }, () => {
      const el = document.createElement("article");
      el.className = "card skeleton";
      el.innerHTML = '<div class="photo"><div class="media"><div class="ph"></div></div></div><div class="body"><div class="sk-line w80"></div><div class="sk-line w60"></div><div class="sk-line w40"></div></div>';
      return el;
    }));
  }

  // All matching cars come back at once (counts stay exact); cards are drawn in batches as you scroll.
  const BATCH = 120;
  let pending = [];
  let drawn = 0;
  const more = document.createElement("div");
  more.className = "grid-sentinel";
  more.setAttribute("aria-hidden", "true");
  const moreObserver = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) drawMore();
  }, { rootMargin: "1200px 0px" });
  function drawMore() {
    const next = pending.slice(drawn, drawn + BATCH);
    grid.append(...next.map((x, i) => card(x, i)));
    drawn += next.length;
    if (drawn >= pending.length) { moreObserver.unobserve(more); more.remove(); }
    else grid.after(more);
  }
  function renderCards(cars) {
    pending = cars;
    drawn = 0;
    grid.replaceChildren();
    drawMore();
    if (drawn < pending.length) moreObserver.observe(more);
  }

  async function getJSON(url) {
    const r = await fetch(url);
    if (!r.ok) {
      let detail = "";
      try { detail = (await r.json()).detail; } catch {}
      throw new Error(typeof detail === "string" && detail ? detail : `HTTP ${r.status}`);
    }
    return r.json();
  }

  async function load({ quiet = false } = {}) {
    const seq = ++reqSeq;
    grid.setAttribute("aria-busy", "true");
    if (!quiet && !grid.children.length) skeletons();
    let data, fac;
    try {
      [data, fac] = await Promise.all([getJSON(`/api/cars?${query({ forApi: true })}`), getJSON("/api/facets")]);
    } catch (err) {
      if (seq === reqSeq) {
        toast(`Could not load cars (${err.message})`);
        grid.setAttribute("aria-busy", "false");
        if (grid.querySelector(".skeleton")) grid.replaceChildren();
      }
      return;
    }
    if (seq !== reqSeq) return;
    facets = fac;
    syncSelects();
    render(data);
  }

  const currentView = () => (state.show !== "visible" ? "hidden" : state.favourites ? "favs" : "main");

  function render(data) {
    lastData = data;
    const drops = data.cars.filter((c) => c.price_drop);
    const chip = $("#drops-chip");
    chip.setAttribute("aria-pressed", String(state.drops));
    $(".n", chip).textContent = drops.length || "";
    chip.disabled = !drops.length && !state.drops;
    const cars = state.drops ? drops : data.cars;
    const view = currentView();
    renderHidden(facets.hidden || {});
    renderNavAndStats(data, drops, view);

    $("#view-back").hidden = view === "main";
    const h1 = $("#result-title");
    h1.textContent = view === "hidden" ? KIND_LABELS[state.show] : view === "favs" ? "Favourites" : "Cars";
    const c = document.createElement("span");
    c.className = "count";
    c.textContent = cars.length;
    h1.append(c);
    const fresh = cars.filter((x) => x.is_new).length;
    const parts = [];
    if (state.drops) parts.push("price drops only");
    if (view === "main") parts.push(fresh ? `${fresh} new in the last 24 h` : "Nothing new in the last 24 h");
    parts.push(SORT_NOTES[state.sort] || "");
    if (state.sort.startsWith("price")) parts.push(`no price or under ${fmt(PRICE_FLOOR)} MAD last`);
    $("#result-sub").textContent = view === "hidden" ? `${KIND_NOTES[state.show]} · ${parts.join(" · ")}` : parts.filter(Boolean).join(" · ");

    const empty = cars.length === 0;
    $("#empty").hidden = !empty;
    if (empty) {
      const nothingYet = (facets.total || 0) === 0 && view === "main" && !activeFilterCount();
      $("#empty-title").textContent = nothingYet ? "No cars yet" : "Nothing matches these filters";
      $("#empty-text").textContent = nothingYet
        ? "Press Refresh now, or run uv run autodeals scrape, to fetch the first ads."
        : "Try a wider price or year range, or another brand.";
      $("#empty-reset").hidden = nothingYet;
    }
    renderCards(cars);
    grid.setAttribute("aria-busy", "false");
    markZeroCounts();
  }

  function renderNavAndStats(data, drops, view) {
    const main = view === "main";
    $("#stats").hidden = !main;
    $("#nav-all").setAttribute("aria-current", String(main && !state.drops));
    $("#nav-drops").setAttribute("aria-pressed", String(main && state.drops));
    $("#nav-favs").setAttribute("aria-pressed", String(view === "favs"));
    const hiddenTotal = Object.values(facets.hidden || {}).reduce((a, b) => a + b, 0);
    $("#nav-all-n").textContent = facets.total ?? "";
    $("#nav-favs-n").textContent = facets.favourites ?? "";
    if (!main) return;
    $("#stat-total").textContent = data.cars.length;
    $("#stat-new").textContent = data.cars.filter((c) => c.is_new).length;
    $("#stat-drops").textContent = drops.length;
    $("#stat-hidden").textContent = hiddenTotal;
    $("#nav-drops-n").textContent = drops.length;
    $("#nav-drops").disabled = !drops.length && !state.drops;
  }

  function renderHidden(counts) {
    const ul = $("#hidden-counts");
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    $("#hidden-total").textContent = total ? `${total} total` : "";
    $("#hidden-collapsed-n").textContent = total || "";
    ul.replaceChildren(...(BOOT.hiddenKinds || Object.keys(KIND_LABELS)).map((k) => {
      const li = document.createElement("li");
      li.dataset.kind = k;
      const b = document.createElement("button");
      b.type = "button";
      b.innerHTML = '<span class="swatch"></span><span class="lbl"></span><span class="n"></span>';
      $(".lbl", b).textContent = KIND_LABELS[k] || k;
      $(".n", b).textContent = counts[k] ?? 0;
      b.title = KIND_NOTES[k] || "";
      b.disabled = !counts[k] && state.show !== k;
      b.setAttribute("aria-current", String(state.show === k));
      b.addEventListener("click", () => {
        state.show = state.show === k ? "visible" : k;
        state.favourites = false;
        changed();
        closeDrawer();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
      li.append(b);
      return li;
    }));
  }

  // ---- cards ----
  function badge(text, cls, tip) {
    const s = document.createElement("span");
    s.className = `badge ${cls}`;
    s.textContent = text;
    if (tip) { s.title = tip; s.tabIndex = 0; }
    return s;
  }

  function fillPhotosAndTitle(el, c) {
    const media = $(".media", el);
    const img = $("img", media);
    for (const a of [media, $(".title", el), $(".open-ad", el)]) if (c.http_url) a.href = c.http_url;
    if (!c.http_url) $(".open-ad", el).hidden = true;
    // real Facebook vehicle cards carry no title until the ad page is read
    const title = c.title || [c.brand, c.model, c.year].filter(Boolean).join(" ") || "Untitled ad";
    $(".title", el).textContent = title;
    $(".title", el).title = title;
    const photos = c.photos || [];
    let idx = 0;
    const show = (n) => {
      idx = (n + photos.length) % photos.length;
      media.classList.remove("loaded");
      img.src = photos[idx];
      $(".counter", el).textContent = `${idx + 1} / ${photos.length}`;
    };
    img.addEventListener("load", () => media.classList.add("loaded"));
    img.addEventListener("error", () => { media.classList.add("nophoto"); media.classList.remove("loaded"); });
    if (photos.length) show(0); else media.classList.add("nophoto");
    if (photos.length > 1) {
      $(".nav", el).hidden = false;
      $(".prev", el).addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); show(idx - 1); });
      $(".next", el).addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); show(idx + 1); });
    }
  }

  function fillPrice(el, c) {
    const price = $(".price", el);
    const small = document.createElement("small");
    const b = document.createElement("b");
    if (c.price_mad == null) {
      small.textContent = "Price";
      b.textContent = "On request";
    } else {
      small.textContent = c.low_price ? "Price as listed, probably a placeholder" : "Price";
      b.textContent = fmt(c.price_mad);
      const unit = document.createElement("span");
      unit.textContent = "MAD";
      b.append(unit);
    }
    if (c.low_price) price.classList.add("low");
    price.append(small, b);
  }

  function fillFacts(el, c) {
    const facts = $(".facts", el);
    const fact = (text, unknown = false, tip = "") => {
      const span = document.createElement("span");
      span.textContent = text;
      if (unknown) span.className = "unk";
      if (tip) span.title = tip;
      facts.append(span);
    };
    if (c.year) fact(String(c.year)); else fact("Year ?", true, "Year not stated");
    if (c.mileage_km != null) fact(`${fmt(c.mileage_km)} km`); else fact("km ?", true, "Mileage not stated");
    if (c.fuel) fact(FUEL_LABELS[c.fuel] || c.fuel);
    if (c.transmission) fact(GEAR_LABELS[c.transmission] || c.transmission);
  }

  function fillMeta(el, c) {
    $(".place", el).textContent = c.city || "—";
    const when = c.posted_at || c.first_seen;
    const age = $(".age", el);
    age.textContent = ago(when);
    if (when) age.title = `${c.posted_at ? "Posted" : "First seen"} ${new Date(when).toLocaleString()}`;
    const src = $(".src", el);
    src.classList.add(c.source);
    src.textContent = SOURCE_LABELS[c.source] || c.source;
  }

  function fillBadges(el, c) {
    const badges = $(".badges", el);
    if (c.is_new) badges.append(badge("New", "new"));
    if (c.price_drop) {
      const when = c.price_changed_at ? ` on ${new Date(c.price_changed_at).toLocaleDateString()}` : "";
      badges.append(badge(`−${fmt(c.price_drop)} MAD`, "drop", `Was ${fmt(c.prev_price)} MAD${when}`));
    }
    if (c.hidden_kind) badges.append(badge(KIND_LABELS[c.hidden_kind] || c.hidden_kind, "cat", KIND_NOTES[c.hidden_kind]));
    if (c.first_owner) badges.append(badge("First owner", "plain"));
  }

  function wireActions(el, c) {
    paintStatus(el, c);
    for (const b of $$(".act", el)) b.addEventListener("click", () => setStatus(el, c, b.dataset.status));
    paintNote(el, c);
    $(".add-note", el).addEventListener("click", () => openNote(el, c));
    $(".note-line", el).addEventListener("click", () => openNote(el, c));
  }

  function card(c, i) {
    const el = tpl.content.firstElementChild.cloneNode(true);
    el.style.setProperty("--i", Math.min(i, 8));
    el.dataset.id = c.id;
    for (const fill of [fillPhotosAndTitle, fillPrice, fillFacts, fillMeta, fillBadges, wireActions]) fill(el, c);
    return el;
  }

  // ---- favourite / not interested / note ----
  const STATUS_LABELS = { favourite: "Favourite", not_interested: "Not interested" };
  function paintStatus(el, c) {
    for (const b of $$(".act", el)) {
      const on = c.user_status === b.dataset.status;
      b.setAttribute("aria-pressed", String(on));
      b.title = on ? `${STATUS_LABELS[b.dataset.status]}. Click to undo.` : b.getAttribute("aria-label");
    }
    el.classList.toggle("is-fav", c.user_status === "favourite");
  }

  async function postJSON(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  }

  const belongsHere = (c) => {
    if (state.show !== "visible") return state.show === "not_interested" ? c.user_status === "not_interested" : c.user_status !== "not_interested";
    if (c.user_status === "not_interested") return false;
    return !state.favourites || c.user_status === "favourite";
  };

  async function setStatus(el, c, clicked) {
    const previous = c.user_status ?? null;
    const next = previous === clicked ? null : clicked;
    c.user_status = next;
    paintStatus(el, c);
    const leaving = !belongsHere(c);
    if (leaving) el.classList.add("leaving");
    try {
      Object.assign(c, await postJSON(`/api/cars/${c.id}/status`, { status: next }));
    } catch (e) {
      c.user_status = previous;
      paintStatus(el, c);
      el.classList.remove("leaving");
      toast(`Could not save (${e.message})`);
      return;
    }
    if (leaving) setTimeout(() => load({ quiet: true }), 280);
    else load({ quiet: true });
    if (next === "not_interested" || (leaving && previous)) {
      toast(next === "not_interested" ? "Hidden as not interested" : `Removed from ${STATUS_LABELS[previous]}s`, {
        action: "Undo",
        onAction: async () => {
          try { await postJSON(`/api/cars/${c.id}/status`, { status: previous }); } catch (e) { toast(`Undo failed (${e.message})`); }
          load({ quiet: true });
        },
      });
    }
  }

  function paintNote(el, c) {
    const line = $(".note-line", el);
    line.hidden = !c.note;
    $("span", line).textContent = c.note || "";
    line.title = c.note ? `${c.note}\n\nClick to edit` : "";
    $(".add-note span", el).textContent = c.note ? "Edit note" : "Add note";
  }

  function openNote(el, c) {
    const box = $(".note-editor", el);
    const ta = $("textarea", box);
    const count = $(".note-count", box);
    if (!box.hidden) { ta.focus(); return; }
    box.hidden = false;
    $(".note-line", el).hidden = true;
    ta.value = c.note || "";
    const upd = () => { count.textContent = ta.value.length > 800 ? `${ta.value.length} / 1000` : ""; };
    upd();
    ta.oninput = upd;
    ta.focus();
    const close = () => { box.hidden = true; paintNote(el, c); };
    const save = async () => {
      const previous = c.note ?? null;
      const next = ta.value.trim() || null;
      c.note = next;
      close();
      try {
        Object.assign(c, await postJSON(`/api/cars/${c.id}/note`, { note: next }));
        paintNote(el, c);
      } catch (e) {
        c.note = previous;
        paintNote(el, c);
        toast(`Could not save the note (${e.message})`);
      }
    };
    $(".note-save", box).onclick = save;
    $(".note-cancel", box).onclick = close;
    ta.onkeydown = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) save();
    };
  }

  function toast(msg, { action, onAction, ms = 4200 } = {}) {
    const el = document.createElement("div");
    el.className = "toast";
    const span = document.createElement("span");
    span.textContent = msg;
    el.append(span);
    const close = () => { el.classList.add("out"); setTimeout(() => el.remove(), 260); };
    if (action) {
      const b = document.createElement("button");
      b.textContent = action;
      b.addEventListener("click", () => { close(); onAction?.(); });
      el.append(b);
    }
    $("#toasts").append(el);
    setTimeout(close, ms);
  }

  // ---- scrape status and "Refresh now" ----
  function summarize(runs) {
    const out = {};
    for (const s of SOURCES) {
      const rs = runs.filter((r) => r.source === s);
      if (!rs.length) continue;
      const latest = rs.map((r) => r.finished_at).sort().at(-1);
      out[s] = {
        latest,
        ok: rs.filter((r) => r.status === "ok").length,
        total: rs.length,
        seen: rs.reduce((a, r) => a + (r.n_seen || 0), 0),
        login: rs.some((r) => r.status === "login_required"),
        errors: rs.filter((r) => r.error).map((r) => `${r.city_slug}: ${r.error}`),
      };
    }
    return out;
  }

  let lastStatus = null;
  async function loadStatus() {
    try {
      const s = await getJSON("/api/status");
      lastStatus = s;
      $("#banner").hidden = !s.facebook_login_required;
      const sum = summarize(s.runs);
      const box = $("#run-status");
      const rows = SOURCES.filter((src) => sum[src]).map((src) => {
        const x = sum[src];
        const row = document.createElement("div");
        row.className = "row";
        const led = document.createElement("span");
        led.className = `led ${x.ok === x.total ? "" : x.ok ? "warn" : "bad"}`;
        const msg = x.login ? "login needed" : `${x.ok}/${x.total} cities ok`;
        row.append(led, `${SOURCE_LABELS[src]} · ${msg} · ${ago(x.latest)}`);
        row.title = x.errors.length ? x.errors.join("\n") : `${x.seen} ads seen in the last run of each city`;
        return row;
      });
      if (!rows.length) {
        const row = document.createElement("div");
        row.className = "row";
        row.textContent = "Never scraped yet";
        rows.push(row);
      }
      box.replaceChildren(...rows);
      const line = SOURCES.filter((src) => sum[src]).map((src) => `${SOURCE_LABELS[src]} ${ago(sum[src].latest)}`);
      const lastRun = $("#last-run");
      lastRun.textContent = s.running ? "Scraping now…" : line.length ? `Last scrape: ${line.join(" · ")}` : "Never scraped yet";
      lastRun.title = s.facebook_blocked ? `Marketplace: ${s.facebook_blocked}` : "";
      return s;
    } catch { return null; }
  }
  const latestFinish = (s) => (s?.runs || []).map((r) => r.finished_at).sort().at(-1) || null;

  const refreshBtn = $("#refresh");
  function busyRefreshing(on) {
    refreshBtn.disabled = on;
    refreshBtn.classList.toggle("busy", on);
    $("span", refreshBtn).textContent = on ? "Scraping…" : "Refresh now";
  }
  let polling = false;
  async function pollUntilDone() {
    if (polling) return;
    polling = true;
    busyRefreshing(true);
    let seen = latestFinish(lastStatus);
    const started = Date.now();
    const tick = async () => {
      const s = await loadStatus();
      const latest = latestFinish(s);
      if (latest && latest !== seen) { seen = latest; load({ quiet: true }); }
      if ((s && !s.running) || Date.now() - started > 30 * 60 * 1000) {
        polling = false;
        busyRefreshing(false);
        load({ quiet: true });
        if (s && !s.running) toast("Scrape finished");
        return;
      }
      setTimeout(tick, 4000);
    };
    setTimeout(tick, 2000);
  }
  refreshBtn.addEventListener("click", async () => {
    if (refreshBtn.disabled) return;
    busyRefreshing(true);
    let res;
    try {
      const r = await fetch("/api/refresh", { method: "POST" });
      if (r.status === 503) throw new Error("no scheduler, start with uv run autodeals serve");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      res = await r.json();
    } catch (e) {
      toast(`Could not start a scrape (${e.message})`);
      busyRefreshing(false);
      return;
    }
    if (res.avito === "busy") toast("A scrape is already running");
    else {
      const fb = res.facebook === "started" ? "Avito and Marketplace" : "Avito";
      toast(`Scraping ${fb}. New cars appear here as each city finishes.`);
      if (res.facebook !== "started") setTimeout(() => toast(`Marketplace skipped: ${res.facebook}`, { ms: 7000 }), 400);
    }
    await loadStatus();
    pollUntilDone();
  });

  // ---- chrome: theme, drawer, rail ----
  $("#theme-toggle").addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    try { localStorage.setItem("autodeals.theme", root.dataset.theme); } catch {}
  });

  const sidebar = $("#sidebar");
  const scrim = $("#scrim");
  function openDrawer() { sidebar.classList.add("open"); scrim.hidden = false; }
  function closeDrawer() { sidebar.classList.remove("open"); scrim.hidden = true; }
  $("#open-drawer").addEventListener("click", openDrawer);
  $("#close-drawer").addEventListener("click", closeDrawer);
  scrim.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

  const railToggle = $("#rail-toggle");
  function setRail(collapsed) {
    document.documentElement.dataset.rail = collapsed ? "collapsed" : "open";
    railToggle.setAttribute("aria-expanded", String(!collapsed));
    const label = collapsed ? "Expand sidebar" : "Collapse sidebar";
    railToggle.setAttribute("aria-label", label);
    railToggle.title = label;
    try { localStorage.setItem("autodeals.rail", collapsed ? "collapsed" : "open"); } catch {}
  }
  railToggle.addEventListener("click", () => setRail(document.documentElement.dataset.rail !== "collapsed"));
  $("#hidden-collapsed").addEventListener("click", () => setRail(false));
  setRail(document.documentElement.dataset.rail === "collapsed");
  function markZeroCounts() {
    for (const n of $$(".sidebar .n")) n.classList.toggle("zero", !n.textContent.trim() || n.textContent.trim() === "0");
  }

  function initThumbs() {
    for (const group of $$(".segmented")) {
      const thumb = document.createElement("span");
      thumb.className = "thumb";
      thumb.setAttribute("aria-hidden", "true");
      group.prepend(thumb);
      group.classList.add("has-thumb");
      const place = (animate) => {
        const on = group.querySelector('[aria-checked="true"]');
        if (!on || !on.offsetWidth) { thumb.style.opacity = "0"; return; }
        if (!animate) thumb.style.transition = "none";
        thumb.style.opacity = "1";
        thumb.style.width = `${on.offsetWidth}px`;
        thumb.style.height = `${on.offsetHeight}px`;
        thumb.style.transform = `translate(${on.offsetLeft}px, ${on.offsetTop}px)`;
        if (!animate) { void thumb.offsetWidth; thumb.style.transition = ""; }
      };
      place(false);
      new MutationObserver(() => place(true)).observe(group, { subtree: true, attributes: true, attributeFilter: ["aria-checked"] });
      new ResizeObserver(() => place(false)).observe(group);
      document.fonts?.ready.then(() => place(false));
    }
  }

  initThumbs();
  readUrl();
  $("#stats").hidden = currentView() !== "main";
  syncForm();
  load();
  loadStatus().then((s) => { if (s?.running) pollUntilDone(); });
  setInterval(() => { if (!document.hidden && !polling) loadStatus(); }, 60_000);
  window.addEventListener("popstate", () => { readUrl(); syncForm(); load(); });
})();
