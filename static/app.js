/* requestboard frontend: no build step, no dependencies. */
(() => {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const API = "/api/board";

  const els = {
    progress: $("#in-progress"),
    completed: $("#completed"),
    nProgress: $("#n-progress"),
    nDone: $("#n-done"),
    stats: $("#stats"),
    updated: $("#updated"),
    refresh: $("#refresh"),
    ring: $("#refresh-fill"),
    offline: $("#offline"),
    detail: $("#detail"),
    detailBody: $("#detail-body"),
    backdrop: $("#backdrop"),
  };

  const state = {
    data: null,
    byId: new Map(),
    lastOk: 0,
    nextAt: 0,
    refreshMs: 60_000,
    timer: null,
    loading: false,
    // detail
    openId: null,
    pinned: false,
    anchor: null,
    openTimer: null,
    closeTimer: null,
    seasonToggles: new Map(), // "id:season" -> bool (user's open/closed choice)
  };

  const hoverMQ = matchMedia("(hover: hover) and (pointer: fine) and (min-width: 720px)");
  const isPop = () => hoverMQ.matches;

  /* ───────────── formatting ───────────── */

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);

  const DAY = 86_400_000;
  const fmtShort = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
  const fmtWeekday = new Intl.DateTimeFormat(undefined, { weekday: "short" });
  const fmtFull = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" });

  const fmtMonthYear = new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric" });
  const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

  /* Radarr release dates are calendar dates stored as midnight UTC. Shifting them
     to local time would show the day before in the Americas, so keep the date. */
  function toDate(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T00:00:00(?:\.0+)?Z$/.exec(iso);
    return m ? new Date(+m[1], m[2] - 1, +m[3]) : new Date(iso);
  }

  function future(iso) {
    const d = toDate(iso);
    const days = Math.round((startOfDay(d) - startOfDay(new Date())) / DAY);
    if (days <= 0) return "today";
    if (days === 1) return "tomorrow";
    if (days < 7) return fmtWeekday.format(d);
    if (days > 180) return fmtMonthYear.format(d);
    return fmtShort.format(d);
  }

  function ago(iso) {
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
    const d = Math.floor(s / 86400);
    return d === 1 ? "yesterday" : `${d}d ago`;
  }

  function eta(sec) {
    if (sec == null) return "";
    if (sec < 60) return "<1m";
    const m = Math.round(sec / 60);
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    return `${h}h ${m % 60}m`;
  }

  const pct = (p) => `${Math.round((p ?? 0) * 100)}%`;
  const pad2 = (n) => String(n).padStart(2, "0");

  function seasonLabel(seasons) {
    if (!seasons.length) return "";
    if (seasons.length === 1) return `Season ${seasons[0]}`;
    const contiguous = seasons.every((s, i) => i === 0 || s === seasons[i - 1] + 1);
    return contiguous
      ? `Seasons ${seasons[0]}–${seasons[seasons.length - 1]}`
      : `Seasons ${seasons.join(", ")}`;
  }

  const metaLine = (it) =>
    [it.kind === "movie" ? "Movie" : seasonLabel(it.seasons), it.year].filter(Boolean).join(" · ");

  /* ───────────── posters ───────────── */

  const POSTER_PAIRS = [
    ["#458588", "#1d3b3d"], ["#98971a", "#3d3c0a"], ["#d79921", "#5c3f0c"],
    ["#cc241d", "#4a0f0c"], ["#b16286", "#45223a"], ["#689d6a", "#25392a"],
    ["#d65d0e", "#4d2306"], ["#83a598", "#2c3b38"], ["#7c6f64", "#2a2522"],
  ];

  function hash(s) {
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
    return h >>> 0;
  }

  function poster(it) {
    const [a, b] = POSTER_PAIRS[hash(it.title) % POSTER_PAIRS.length];
    const img = it.poster
      ? `<img src="${esc(it.poster)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.remove()">`
      : "";
    return `<div class="poster" style="--a:${a};--b:${b}" aria-hidden="true">
      <span class="poster__kind">${it.kind === "movie" ? "FILM" : "TV"}</span>
      <span class="poster__title">${esc(it.title)}</span>
      ${img}
    </div>`;
  }

  /* ───────────── pieces ───────────── */

  const ICON = {
    bell: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>`,
    x: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>`,
  };

  function bar(it) {
    const c = it.counts;
    if (it.kind === "movie") {
      const e = it.episodes[0];
      if (e.state === "downloading" || e.state === "stalled") {
        const p = Math.max(0.02, e.progress ?? 0);
        return `<div class="bar" role="img" aria-label="${pct(p)} downloaded">
          <span class="bar__seg bar__seg--${e.state}" style="flex-grow:${p}"></span>
          <span class="bar__seg bar__seg--track" style="flex-grow:${1 - p}"></span></div>`;
      }
      return `<div class="bar" role="img" aria-label="${esc(STATE_LABEL[e.state])}">
        <span class="bar__seg bar__seg--${e.state}" style="flex-grow:1"></span></div>`;
    }
    const order = ["downloaded", "downloading", "stalled", "missing", "unaired"];
    const segs = order.filter((k) => c[k] > 0)
      .map((k) => `<span class="bar__seg bar__seg--${k}" style="flex-grow:${c[k]}"></span>`).join("");
    const label = order.filter((k) => c[k] > 0).map((k) => `${c[k]} ${STATE_LABEL[k].toLowerCase()}`).join(", ");
    return `<div class="bar" role="img" aria-label="${esc(label)}">${segs}</div>`;
  }

  const STATE_LABEL = {
    downloaded: "Downloaded",
    downloading: "Downloading",
    stalled: "Stalled",
    missing: "Can't find",
    unaired: "Not aired",
  };

  function countLine(it) {
    const c = it.counts;
    if (it.kind === "movie") {
      const e = it.episodes[0];
      if (e.state === "downloading" && e.queued) return `Queued`;
      if (e.state === "downloading") return `<b>${pct(e.progress)}</b> downloaded`;
      if (e.state === "downloaded") return `Downloaded`;
      if (e.state === "unaired") return `Not released yet`;
      if (e.state === "stalled") return `Stuck at <b>${pct(e.progress)}</b>`;
      return `Not downloaded`;
    }
    if (!c.downloaded && c.unaired === c.total) return `Not aired yet`;
    return `<b>${c.downloaded}</b>/${c.total} downloaded`;
  }

  function chips(it, done) {
    const c = it.counts;
    const out = [];
    if (done) {
      out.push(it.next_air
        ? `<span class="chip chip--next">Caught up · next ep ${esc(future(it.next_air))}</span>`
        : `<span class="chip chip--done">Complete</span>`);
      return out.join("");
    }
    const dl = it.episodes.filter((e) => e.state === "downloading" && !e.queued);
    const queued = it.episodes.filter((e) => e.state === "downloading" && e.queued);
    if (dl.length) {
      const etas = dl.map((e) => e.eta_seconds).filter((x) => x != null);
      const left = etas.length ? eta(Math.max(...etas)) : "";
      out.push(it.kind === "movie"
        ? `<span class="chip chip--downloading">${left ? `${left} left` : "Downloading"}</span>`
        : `<span class="chip chip--downloading">${dl.length} downloading${left ? ` · ${left}` : ""}</span>`);
    }
    if (queued.length) {
      out.push(`<span class="chip chip--downloading">${it.kind === "movie" ? "Queued" : `${queued.length} queued`}</span>`);
    }
    if (c.stalled) out.push(`<span class="chip chip--stalled">${it.kind === "movie" ? "Stalled" : `${c.stalled} stalled`}</span>`);
    if (c.missing) out.push(`<span class="chip chip--missing">${it.kind === "movie" ? "Can't find it yet" : `${c.missing} can't find`}</span>`);
    if (it.next_air) {
      out.push(`<span class="chip chip--muted">${it.kind === "movie" ? "Out" : "Next ep"} ${esc(future(it.next_air))}</span>`);
    }
    return out.join("");
  }

  function pingHTML(it, fresh = false) {
    if (!it.stuck || it.completed_at) return "";
    if (it.pinged) return `<span class="pinged${fresh ? " is-new" : ""}">Ryan's been pinged ✓</span>`;
    return `<button class="ping" type="button" data-ping="${esc(it.id)}" title="Let Ryan know this is stuck">${ICON.bell}Ping</button>`;
  }

  function whoLine(it, done) {
    return done && it.completed_at
      ? `${esc(it.requested_by)} · finished ${esc(ago(it.completed_at))}`
      : `${esc(it.requested_by)} · requested ${esc(ago(it.requested_at))}`;
  }

  function cardHTML(it, done) {
    const c = it.counts;
    const accent = !done && c.missing ? "card--missing" : !done && c.stalled ? "card--stalled" : "";
    return `<article class="card ${accent}" data-id="${esc(it.id)}" tabindex="0"
        aria-haspopup="dialog" aria-label="${esc(it.title)}, ${esc(metaLine(it))}. Show episodes">
      ${poster(it)}
      <div class="card__main">
        <div>
          <h3 class="card__title">${esc(it.title)}</h3>
          <p class="card__meta">${esc(metaLine(it))}</p>
        </div>
        ${bar(it)}
        <div class="card__line">
          <span class="card__count">${countLine(it)}</span>
        </div>
        <div class="chips">${chips(it, done)}</div>
        <div class="card__foot">
          <span class="who">${whoLine(it, done)}</span>
          ${pingHTML(it, state.freshPing === it.id)}
        </div>
      </div>
    </article>`;
  }

  /* ───────────── board render ───────────── */

  function renderList(container, items, done, emptyText) {
    if (!items.length) {
      container.innerHTML = `<div class="empty">${emptyText}</div>`;
      return;
    }
    // Keyed update: only rebuild cards whose content changed.
    const existing = new Map([...container.querySelectorAll(".card")].map((el) => [el.dataset.id, el]));
    container.querySelectorAll(":scope > :not(.card)").forEach((el) => el.remove());
    let prev = null;
    for (const it of items) {
      const html = cardHTML(it, done);
      let el = existing.get(it.id);
      if (!el || el._html !== html) {
        const tpl = document.createElement("template");
        tpl.innerHTML = html.trim();
        const fresh = tpl.content.firstElementChild;
        fresh._html = html;
        bindCard(fresh);
        if (el) el.replaceWith(fresh);
        el = fresh;
      }
      existing.delete(it.id);
      if (prev ? prev.nextElementSibling !== el : container.firstElementChild !== el) {
        prev ? prev.after(el) : container.prepend(el);
      }
      el.classList.toggle("is-open", it.id === state.openId);
      prev = el;
    }
    existing.forEach((el) => el.remove());
  }

  function renderStats(d) {
    const stuck = d.in_progress.filter((i) => i.stuck).length;
    const parts = [
      `<span class="stat"><b>${d.in_progress.length}</b> in progress</span>`,
      stuck ? `<span class="stat stat--warn"><b>${stuck}</b> stuck</span>` : "",
      `<span class="stat stat--good"><b>${d.completed.length}</b> done lately</span>`,
    ];
    els.stats.innerHTML = parts.join("");
  }

  function render() {
    const d = state.data;
    if (!d) return;
    state.byId = new Map([...d.in_progress, ...d.completed].map((i) => [i.id, i]));
    renderStats(d);
    els.nProgress.textContent = d.in_progress.length || "";
    els.nDone.textContent = d.completed.length || "";
    renderList(els.progress, d.in_progress, false, "Nothing in progress. Everything requested is downloaded.");
    renderList(els.completed, d.completed, true, "Nothing finished in the last 14 days.");
    state.freshPing = null;

    if (state.openId) {
      const card = document.querySelector(`.card[data-id="${CSS.escape(state.openId)}"]`);
      if (!card || !state.byId.has(state.openId)) closeDetail(true);
      else { state.anchor = card; renderDetail(true); }
    }
  }

  /* ───────────── fetching ───────────── */

  async function load() {
    if (state.loading) return;
    state.loading = true;
    els.refresh.classList.add("is-loading");
    try {
      const res = await fetch(API, { cache: "no-store" });
      if (!res.ok) {
        const err = new Error(res.status);
        try { err.detail = (await res.json()).detail; } catch {}
        throw err;
      }
      state.data = await res.json();
      state.lastOk = Date.now();
      state.refreshMs = (state.data.refresh_seconds || 60) * 1000;
      showProblem(state.data.stale
        ? `Couldn't reach ${serviceName(state.data.errors)} just now. Showing the last update from ${fmtTime.format(new Date(state.data.generated_at))}.`
        : null);
      render();
    } catch (err) {
      showProblem(state.data
        ? "Can't reach the server right now. Showing the last update and retrying."
        : `Couldn't load requests${err.detail ? ` (${err.detail})` : ""}. Retrying…`);
      if (!state.data) {
        els.progress.innerHTML = `<div class="empty">Nothing to show yet. Retrying…</div>`;
      }
    } finally {
      state.loading = false;
      els.refresh.classList.remove("is-loading");
      schedule();
      tick();
    }
  }

  const fmtTime = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

  function serviceName(errors) {
    const text = (errors || []).join(" ").toLowerCase();
    return ["seerr", "sonarr", "radarr"].filter((s) => text.includes(s))
      .map((s) => s[0].toUpperCase() + s.slice(1)).join(" and ") || "a service";
  }

  function showProblem(msg) {
    state.problem = !!msg;
    els.offline.hidden = !msg;
    if (msg) els.offline.textContent = msg;
  }

  function schedule() {
    clearTimeout(state.timer);
    const wait = state.problem ? 15_000 : state.refreshMs;
    state.nextAt = Date.now() + wait;
    state.timer = setTimeout(load, wait);
  }

  function tick() {
    if (state.lastOk) els.updated.textContent = `updated ${ago(new Date(state.lastOk).toISOString())}`;
    else if (state.problem) els.updated.textContent = "retrying…";
    const total = state.refreshMs;
    const left = Math.max(0, state.nextAt - Date.now());
    const C = 50.27;
    els.ring.style.strokeDashoffset = String(C * (left / total));
  }

  setInterval(tick, 1000);
  els.refresh.addEventListener("click", load);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && Date.now() - state.lastOk > 20_000) load();
  });

  /* ───────────── ping ───────────── */

  document.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-ping]");
    if (!btn) return;
    ev.stopPropagation();
    const id = btn.dataset.ping;
    btn.classList.add("is-busy");
    try {
      const res = await fetch(`/api/ping/${encodeURIComponent(id)}`, { method: "POST" });
      if (!res.ok) throw new Error(res.status);
      const it = state.byId.get(id);
      if (it) it.pinged = true;
      state.freshPing = id;
      render();
    } catch {
      btn.classList.remove("is-busy");
      btn.textContent = "Couldn't send, try again";
    }
  }, true);

  /* ───────────── detail: content ───────────── */

  function epState(e) {
    switch (e.state) {
      case "downloaded": return "Downloaded";
      case "downloading":
        if (e.queued) return "Queued";
        return `${pct(e.progress)}${e.eta_seconds != null ? ` · ${eta(e.eta_seconds)}` : ""}`;
      case "stalled": return `Stalled${e.progress != null ? ` · ${pct(e.progress)}` : ""}`;
      case "missing": return "Can't find";
      case "unaired": return e.air_date ? `Airs ${future(e.air_date)}` : "Not aired";
    }
    return e.state;
  }

  function epRow(e, movie) {
    const num = movie ? "FILM" : `E${pad2(e.episode)}`;
    const title = movie ? (e.state === "unaired" && e.air_date ? `Release ${fmtFull.format(toDate(e.air_date))}` : "Movie file") : e.title;
    const p = e.state === "downloading" ? ` style="--p:${pct(e.progress)}"` : "";
    const tipText = e.state === "stalled" && e.note ? e.note
      : e.air_date && !movie ? `Aired ${fmtFull.format(toDate(e.air_date))}` : "";
    const tip = tipText ? ` title="${esc(tipText)}"` : "";
    return `<li class="ep ep--${e.state}"${p}${tip}>
      <span class="ep__num">${num}</span>
      <span class="ep__title">${esc(title)}</span>
      <span class="ep__state"><i class="dot"></i>${esc(epState(e))}</span>
    </li>`;
  }

  /* Long runs of downloaded / not-aired episodes collapse into one row so the
     interesting ones (downloading, stuck) are visible without scrolling. */
  const RUN_MIN = 4;
  const RUN_STATES = new Set(["downloaded", "unaired"]);

  function seasonRows(seasonKey, eps) {
    const out = [];
    let i = 0;
    while (i < eps.length) {
      const st = eps[i].state;
      let j = i;
      while (j < eps.length && eps[j].state === st) j++;
      const run = eps.slice(i, j);
      if (RUN_STATES.has(st) && run.length >= RUN_MIN) {
        const key = `${seasonKey}:run${run[0].episode}`;
        const open = state.seasonToggles.get(key) === true;
        const first = run[0].episode, last = run[run.length - 1].episode;
        const label = st === "downloaded"
          ? `${run.length} downloaded`
          : run[0].air_date ? `Airs from ${future(run[0].air_date)}` : `${run.length} not aired`;
        out.push(`<li><button class="ep ep--run ep--${st}" type="button" data-run="${esc(key)}" aria-expanded="${open}">
          <span class="ep__num"><i class="chev"></i></span>
          <span class="ep__title">Episodes ${first}–${last}</span>
          <span class="ep__state"><i class="dot"></i>${esc(label)}</span>
        </button></li>`);
        if (open) out.push(...run.map((e) => epRow(e, false)));
      } else {
        out.push(...run.map((e) => epRow(e, false)));
      }
      i = j;
    }
    return out.join("");
  }

  function detailHTML(it) {
    const done = !!it.completed_at;
    const movie = it.kind === "movie";
    let list;
    if (movie) {
      list = `<ul class="eps">${epRow(it.episodes[0], true)}</ul>`;
    } else {
      const bySeason = new Map();
      for (const e of it.episodes) {
        if (!bySeason.has(e.season)) bySeason.set(e.season, []);
        bySeason.get(e.season).push(e);
      }
      const multi = bySeason.size > 1;
      list = [...bySeason].map(([s, eps]) => {
        const have = eps.filter((e) => e.state === "downloaded").length;
        const complete = have === eps.length;
        const key = `${it.id}:${s}`;
        const open = state.seasonToggles.has(key) ? state.seasonToggles.get(key) : !(multi && complete);
        const head = `Season ${s} <span>${have}/${eps.length}</span>`;
        const rows = `<ul class="eps">${seasonRows(key, eps)}</ul>`;
        return multi
          ? `<details class="d-group" data-key="${esc(key)}"${open ? " open" : ""}><summary class="d-season">${head}</summary>${rows}</details>`
          : `<h4 class="d-season">${head}</h4>${rows}`;
      }).join("");
    }

    const notes = [];
    if (!done && it.counts.stalled) notes.push("Stalled downloads usually sort themselves out. They get dropped and searched for again automatically.");
    if (!done && it.counts.missing) notes.push(`“Can't find” means there's nothing good to download yet. It keeps looking.`);

    return `
      <header class="d-head">
        ${poster(it)}
        <div class="d-head__text">
          <h3 id="detail-title">${esc(it.title)}</h3>
          <p>${esc(metaLine(it))}</p>
        </div>
        <button class="d-close" type="button" data-close aria-label="Close">${ICON.x}</button>
      </header>
      <div class="d-summary">
        ${bar(it)}
        <div class="card__line"><span class="card__count">${countLine(it)}</span></div>
        <div class="chips">${chips(it, done)}</div>
      </div>
      <div class="d-list">${list}</div>
      ${notes.length ? `<p class="d-note">${notes.map(esc).join(" ")}</p>` : ""}
      <footer class="d-foot"><span class="who">${whoLine(it, done)}</span>${pingHTML(it, state.freshPing === it.id)}</footer>`;
  }

  function renderDetail(keepScroll) {
    const it = state.byId.get(state.openId);
    if (!it) return;
    const oldList = $(".d-list", els.detailBody);
    const scroll = keepScroll && oldList ? oldList.scrollTop : 0;
    els.detailBody.innerHTML = detailHTML(it);
    const list = $(".d-list", els.detailBody);
    if (list) list.scrollTop = scroll;
    els.detailBody.querySelectorAll("details.d-group").forEach((d) => {
      d.addEventListener("toggle", () => {
        state.seasonToggles.set(d.dataset.key, d.open);
        if (isPop()) position();
      });
    });
    if (isPop()) position();
  }

  /* ───────────── detail: open / close / position ───────────── */

  function openDetail(id, card, pinned) {
    clearTimeout(state.openTimer);
    clearTimeout(state.closeTimer);
    const same = state.openId === id && !els.detail.hidden;
    document.querySelectorAll(".card.is-open").forEach((c) => c.classList.remove("is-open"));
    state.openId = id;
    state.anchor = card;
    state.pinned = pinned;
    card.classList.add("is-open");

    const pop = isPop();
    els.detail.classList.toggle("detail--pop", pop);
    els.detail.classList.toggle("detail--sheet", !pop);
    els.detail.classList.toggle("is-pinned", pop && pinned);
    els.detail.setAttribute("aria-modal", String(!pop));

    if (!same) renderDetail(false);
    els.detail.hidden = false;

    if (!pop) {
      els.backdrop.hidden = false;
      document.body.classList.add("lock");
    }
    requestAnimationFrame(() => {
      els.detail.classList.add("is-shown");
      els.backdrop.classList.add("is-shown");
      if (pop) position();
      if (!pop || pinned) $(".d-close", els.detail)?.focus({ preventScroll: true });
    });
  }

  function closeDetail(instant = false) {
    clearTimeout(state.openTimer);
    clearTimeout(state.closeTimer);
    if (!state.openId) return;
    const returnTo = state.pinned || !isPop() ? state.anchor : null;
    state.openId = null;
    state.pinned = false;
    document.querySelectorAll(".card.is-open").forEach((c) => c.classList.remove("is-open"));
    els.detail.classList.remove("is-shown", "is-pinned");
    els.backdrop.classList.remove("is-shown");
    document.body.classList.remove("lock");
    els.detail.style.transform = "";
    const finish = () => {
      if (state.openId) return; // reopened meanwhile
      els.detail.hidden = true;
      els.backdrop.hidden = true;
    };
    instant ? finish() : setTimeout(finish, 280);
    if (returnTo && document.contains(returnTo)) returnTo.focus({ preventScroll: true });
  }

  function position() {
    if (!state.anchor || els.detail.hidden || !isPop()) return;
    const r = state.anchor.getBoundingClientRect();
    const vw = document.documentElement.clientWidth;
    const vh = window.innerHeight;
    const w = els.detail.offsetWidth;
    const h = els.detail.offsetHeight;
    const m = 12;
    const gap = 10;
    let left, top;
    if (r.right + gap + w <= vw - m) {
      left = r.right + gap;
      top = r.top;
    } else if (r.left - gap - w >= m) {
      left = r.left - gap - w;
      top = r.top;
    } else {
      left = Math.min(Math.max(r.left, m), vw - w - m);
      top = r.bottom + gap;
      if (top + h > vh - m) top = r.top - gap - h;
    }
    top = Math.min(Math.max(top, m), Math.max(m, vh - h - m));
    els.detail.style.left = `${Math.round(left)}px`;
    els.detail.style.top = `${Math.round(top)}px`;
  }

  window.addEventListener("resize", () => {
    if (!state.openId) return;
    const pop = isPop();
    if (pop !== els.detail.classList.contains("detail--pop")) closeDetail(true);
    else position();
  });
  window.addEventListener("scroll", () => {
    if (state.openId && isPop()) requestAnimationFrame(position);
  }, { passive: true });

  /* ───────────── card + detail events ───────────── */

  function bindCard(card) {
    const id = card.dataset.id;

    card.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-ping]")) return;
      if (state.openId === id && (state.pinned || !isPop())) closeDetail();
      else openDetail(id, card, true);
    });

    card.addEventListener("keydown", (ev) => {
      if (ev.target !== card) return;
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        openDetail(id, card, true);
      }
    });

    card.addEventListener("mouseenter", () => {
      if (!isPop() || state.pinned) return;
      clearTimeout(state.closeTimer);
      clearTimeout(state.openTimer);
      if (state.openId === id) return;
      state.openTimer = setTimeout(() => openDetail(id, card, false), state.openId ? 60 : 260);
    });

    card.addEventListener("mouseleave", () => {
      clearTimeout(state.openTimer);
      if (!isPop() || state.pinned) return;
      state.closeTimer = setTimeout(() => closeDetail(), 160);
    });
  }

  els.detail.addEventListener("mouseenter", () => clearTimeout(state.closeTimer));
  els.detail.addEventListener("mouseleave", () => {
    if (isPop() && !state.pinned) state.closeTimer = setTimeout(() => closeDetail(), 160);
  });
  els.detail.addEventListener("click", (ev) => {
    const run = ev.target.closest("[data-run]");
    if (run) {
      state.seasonToggles.set(run.dataset.run, run.getAttribute("aria-expanded") !== "true");
      renderDetail(true);
      $(`[data-run="${CSS.escape(run.dataset.run)}"]`, els.detail)?.focus({ preventScroll: true });
    }
    if (ev.target.closest("[data-close]")) closeDetail();
    else if (isPop() && !state.pinned) { // clicking into a hover popover pins it
      state.pinned = true;
      els.detail.classList.add("is-pinned");
    }
  });
  els.backdrop.addEventListener("click", () => closeDetail());

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && state.openId) closeDetail();
  });

  document.addEventListener("pointerdown", (ev) => {
    if (!state.openId || !isPop() || !state.pinned) return;
    if (els.detail.contains(ev.target) || ev.target.closest(".card")) return;
    closeDetail();
  });

  /* Swipe-down to dismiss the bottom sheet. */
  (() => {
    let startY = 0, dy = 0, dragging = false;
    els.detail.addEventListener("touchstart", (ev) => {
      if (isPop()) return;
      const list = $(".d-list", els.detail);
      const inList = list && list.contains(ev.target);
      if (inList && list.scrollTop > 0) return;
      startY = ev.touches[0].clientY;
      dy = 0;
      dragging = true;
    }, { passive: true });
    els.detail.addEventListener("touchmove", (ev) => {
      if (!dragging) return;
      dy = ev.touches[0].clientY - startY;
      if (dy <= 0) { els.detail.style.transform = ""; return; }
      els.detail.classList.add("is-dragging");
      els.detail.style.transform = `translateY(${dy}px)`;
      if (ev.cancelable) ev.preventDefault();
    }, { passive: false });
    els.detail.addEventListener("touchend", () => {
      if (!dragging) return;
      dragging = false;
      els.detail.classList.remove("is-dragging");
      if (dy > 110) closeDetail();
      else els.detail.style.transform = "";
    });
  })();

  load();
})();
