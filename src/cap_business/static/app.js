// The shell: shows the pages in their frame, their versions, and answers what a page asks.
const POLL_MS = 3000;
const READY_MS = 8000;
const MISSED_PINGS = 3;
const MAX_REPORTS = 5;

const $ = (id) => document.getElementById(id);
const view = document.body.dataset.view;
const texts = await (await fetch("/static/locales/fr.json")).json();
const t = (key, values = {}) =>
  texts[key].replace(/\{(\w+)\}/g, (_, name) => values[name]);

const wanted = new URLSearchParams(location.search).get("page");
let state = null;
let page = null; // the page of the open tab
let data = { revision: null, values: {} };
let frame = null; // { element, slug, version, preview, ready, missed, reports, timer }

// --- Server -------------------------------------------------------------------------------------

async function call(method, path, body) {
  const options = { method, headers: { "X-Cap": "1" } };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 401) {
    location.reload(); // the server answers with the login page
    return new Promise(() => {});
  }
  if (response.status === 204) return null;
  const answer = await response.json();
  if (!response.ok) throw Object.assign(new Error(answer.message), { code: answer.code });
  return answer;
}

// --- Small helpers ------------------------------------------------------------------------------

function make(tag, properties = {}, ...children) {
  const element = Object.assign(document.createElement(tag), properties);
  element.append(...children);
  return element;
}

let statusTimer;
function say(message, lasting = false) {
  clearTimeout(statusTimer);
  $("status").textContent = message;
  if (!lasting) statusTimer = setTimeout(() => { $("status").textContent = ""; }, 5000);
}

const dates = new Intl.DateTimeFormat("fr-FR", {
  timeZone: "Europe/Paris", day: "2-digit", month: "2-digit", year: "numeric",
  hour: "2-digit", minute: "2-digit",
});

// --- Alert above the page (R-PAGE-06) -----------------------------------------------------------

function showAlert(title, detail = "", { previous = true, show = null } = {}) {
  $("alert-title").textContent = title;
  $("alert-detail").textContent = detail;
  $("alert-previous").hidden = !(previous && page?.previous && view === "plan");
  $("alert-show").hidden = !show;
  $("alert-show").onclick = show;
  $("alert").hidden = false;
}
const hideAlert = () => { $("alert").hidden = true; };
$("alert-dismiss").onclick = hideAlert;
$("alert-previous").onclick = () => act($("alert-previous"), async () => {
  const done = await call("POST", `/api/pages/${page.slug}/restore-previous`, { expected: page.version });
  hideAlert();
  await refresh();
  say(done.summary);
});

async function act(button, action) {
  button.disabled = true;
  try {
    await action();
  } catch (error) {
    if (error.code === "version.conflict") await refresh();
    say(error.message, true);
  } finally {
    button.disabled = false;
  }
}

// --- Frame --------------------------------------------------------------------------------------

// Remembers a page being loaded. If it froze the whole tab (browsers that do not give the frame its
// own process), the next visit asks before loading it again.
const loadingKey = (slug, version) => `cap-loading:${slug}:${version}`;

function openFrame(holder, slug, version, preview) {
  closeFrame();
  const element = make("iframe", { title: t("plan.frame") });
  element.setAttribute("sandbox", "allow-scripts"); // R-PAGE-02, never allow-same-origin
  element.src = `/frame/${slug}?v=${version}`;
  frame = { element, slug, version, preview, ready: false, missed: 0, reports: 0 };
  frame.timer = setTimeout(() => frozen(), READY_MS);
  if (!preview) localStorage.setItem(loadingKey(slug, version), "1");
  holder.replaceChildren(element);
}

function closeFrame() {
  if (!frame) return;
  clearTimeout(frame.timer);
  localStorage.removeItem(loadingKey(frame.slug, frame.version));
  frame.element.remove();
  frame = null;
}
addEventListener("pagehide", () => {
  if (frame) localStorage.removeItem(loadingKey(frame.slug, frame.version));
});

function frozen() {
  showAlert(t("plan.frozen"));
  report(t("plan.frozen"));
}

function report(message) {
  if (!frame || frame.preview || frame.reports >= MAX_REPORTS) return;
  frame.reports += 1;
  call("POST", `/api/pages/${frame.slug}/error`, { version: frame.version, message }).catch(() => {});
}

const post = (message) => frame?.element.contentWindow?.postMessage({ cap: 1, ...message }, "*");

function pingFrame() {
  if (!frame?.ready || document.hidden) return;
  frame.missed += 1;
  if (frame.missed === MISSED_PINGS) frozen();
  post({ event: "ping" });
}

// Everything a page says arrives here. Nothing in it is trusted.
addEventListener("message", async (event) => {
  if (!frame || event.source !== frame.element.contentWindow) return;
  const message = event.data;
  if (typeof message !== "object" || message === null || message.cap !== 1) return;
  const from = frame;
  if (message.op === "ready") {
    from.ready = true;
    clearTimeout(from.timer);
    localStorage.removeItem(loadingKey(from.slug, from.version));
    return;
  }
  if (message.op === "pong") {
    from.missed = 0;
    return;
  }
  if (message.op === "error") {
    const text = String(message.message).slice(0, 1000);
    showAlert(t("plan.error"), text);
    report(text);
    return;
  }
  const actions = { get: capGet, set: capSet, open: capOpen };
  if (!Object.hasOwn(actions, message.op) || !Number.isSafeInteger(message.id)) return;
  let answer;
  try {
    answer = { ok: true, value: await actions[message.op](message, from) };
  } catch (error) {
    answer = { ok: false, error: error.message };
  }
  if (frame === from) post({ id: message.id, ...answer });
});

async function capGet({ key }) {
  if (data.revision === null) await loadData();
  if (key === undefined) return data.values;
  return Object.hasOwn(data.values, key) ? data.values[key] : null;
}

async function capSet({ key, value }, from) {
  if (from.preview) return null; // an old version never changes today's data
  if (typeof key !== "string") throw new Error(t("data.bad_key"));
  const answer = await call("PUT", `/api/data/${encodeURIComponent(key)}`, { page: from.slug, value: value ?? null });
  receiveData(answer);
  return null;
}

async function capOpen({ url }) {
  const target = URL.canParse(url) ? new URL(url) : null;
  // Without a click, a page could open addresses by itself and send data out in them.
  const clicked = navigator.userActivation?.isActive ?? true;
  if (!target || !["https:", "obsidian:"].includes(target.protocol) || !clicked) {
    throw new Error(t("plan.open_refused"));
  }
  window.open(target.href, "_blank", "noopener,noreferrer");
  return null;
}

// --- Data ---------------------------------------------------------------------------------------

async function loadData() {
  receiveData(await call("GET", "/api/data"));
}

function receiveData(fresh) {
  const before = data.values;
  const first = data.revision === null;
  data = fresh;
  if (first) return;
  for (const key of new Set([...Object.keys(before), ...Object.keys(fresh.values)])) {
    if (before[key] !== fresh.values[key]) post({ event: "change", key, value: fresh.values[key] ?? null });
  }
}

// --- Views --------------------------------------------------------------------------------------

let tabsShown = "";
function showTabs() {
  // Drawn again only when something changed, to keep the keyboard focus.
  const wantedTabs = JSON.stringify([state.pages, page?.slug]);
  if (wantedTabs === tabsShown) return;
  tabsShown = wantedTabs;
  const base = view === "versions" ? "/versions" : "/";
  const shown = state.pages.filter((p) => view === "versions" || !p.deleted);
  $("tabs").replaceChildren(...shown.map((p) => {
    const link = make("a", { href: `${base}?page=${p.slug}`, textContent: p.title });
    if (p.deleted) link.append(make("small", { textContent: ` (${t("versions.deleted")})` }));
    if (p.slug === page?.slug) link.setAttribute("aria-current", "page");
    return link;
  }));
  const other = view === "versions" ? "/" : "/versions";
  $("switch").textContent = t(view === "versions" ? "nav.plan" : "nav.versions");
  $("switch").href = page && !(view === "versions" && page.deleted) ? `${other}?page=${page.slug}` : other;
}

function showPlan(before) {
  if (!page) {
    closeFrame();
    $("main").replaceChildren(make("p", { className: "empty", textContent: state.trouble ?? t("plan.empty") }));
    return;
  }
  if (frame?.slug === page.slug && frame.version === page.version) return;
  if (before?.slug === page.slug && before.version === page.version) return; // waiting for a choice
  const load = () => {
    hideAlert();
    openFrame($("main"), page.slug, page.version, false);
  };
  if (localStorage.getItem(loadingKey(page.slug, page.version))) {
    showAlert(t("plan.was_frozen"), "", { show: load });
    return;
  }
  if (before) say(t("plan.updated"));
  load();
}

async function showVersions(before) {
  if (!page) return showPlan();
  if (before?.slug === page.slug && before.version === page.version) return;
  const { slug } = page;
  const { versions } = await call("GET", `/api/pages/${slug}/versions`);
  const preview = make("section", { className: "preview" },
    make("p", { className: "empty", textContent: t("versions.hint") }));
  const list = make("ol", { className: "versions" }, ...versions.map((version, index) => {
    const row = make("li", {},
      make("div", { className: "version-head" },
        make("strong", { textContent: t("versions.number", { number: version.number }) }),
        make("time", { dateTime: version.date, textContent: dates.format(new Date(version.date)) })),
      make("p", { textContent: version.summary }));
    if (index === 0) row.querySelector("strong").after(make("span", { className: "badge", textContent: t("versions.current") }));
    if (version.deleted) return row;
    const see = make("button", { textContent: t("versions.preview") });
    see.onclick = () => showPreview(preview, list, row, slug, version);
    const actions = make("div", { className: "actions" }, see);
    if (index > 0) {
      const back = make("button", { className: "primary", textContent: t("versions.restore") });
      back.onclick = () => act(back, async () => {
        await call("POST", `/api/pages/${slug}/restore`, { version: version.id, expected: page.version });
        await refresh();
        say(t("versions.restored", { number: version.number }));
      });
      actions.append(back);
    }
    row.append(actions);
    return row;
  }));
  closeFrame();
  $("main").replaceChildren(make("div", { className: "history" },
    make("section", { className: "list" },
      make("h1", { textContent: `${t("versions.title")} « ${page.title} »` }), list), preview));
}

function showPreview(preview, list, row, slug, version) {
  hideAlert();
  for (const other of list.children) other.classList.toggle("selected", other === row);
  const close = make("button", { className: "close", textContent: t("versions.back") });
  close.onclick = () => {
    closeFrame();
    row.classList.remove("selected");
    preview.classList.remove("open");
    preview.replaceChildren(make("p", { className: "empty", textContent: t("versions.hint") }));
  };
  const holder = make("div", { className: "holder" });
  preview.replaceChildren(make("div", { className: "preview-bar" }, close,
    make("strong", { textContent: t("versions.number", { number: version.number }) }),
    make("span", { textContent: t("versions.preview_note") })), holder);
  preview.classList.add("open");
  openFrame(holder, slug, version.id, true);
}

// --- Watching for changes (R-PAGE-07) -----------------------------------------------------------

// One at a time: a late answer must not bring back an older state.
let queue = Promise.resolve();
const refresh = () => (queue = queue.catch(() => {}).then(readState));

async function readState() {
  const before = page;
  state = await call("GET", "/api/state");
  const shown = state.pages.filter((p) => view === "versions" || !p.deleted);
  page = shown.find((p) => p.slug === (before?.slug ?? wanted)) ?? shown[0] ?? null;
  $("commit").textContent = ` · ${state.app.commit}`;
  $("reload").hidden = state.app.version === document.body.dataset.version;
  document.title = page ? `${page.title} · ${t("app.name")}` : t("app.name");
  showTabs();
  if (view === "versions") await showVersions(before);
  else showPlan(before);
  if (data.revision !== null && state.data !== data.revision) await loadData();
}

let offline = false;
let watching = false;
async function watch() {
  if (!document.hidden && !watching) {
    watching = true;
    try {
      await refresh();
      if (offline) say("");
      offline = false;
    } catch (error) {
      offline = true;
      say(error.code ? error.message : t("shell.offline"), true);
    } finally {
      watching = false;
    }
    pingFrame();
  }
}

document.addEventListener("visibilitychange", () => { if (!document.hidden) watch(); });
$("reload").onclick = () => location.reload();
$("logout").onclick = async () => {
  await call("POST", "/logout");
  location.assign("/");
};
$("news").onclick = async () => {
  $("news-text").textContent = (await call("GET", "/api/changelog")).text;
  $("news-dialog").showModal();
};

await watch();
setInterval(watch, POLL_MS);
