"use strict";
const $ = (id) => document.getElementById(id);
const SOURCES = { gmail: "Gmail", outlook: "Outlook", telegram: "Telegram" };
const VIEWS = { overview: "", inbox: "Inbox", calendar: "Calendar", tasks: "Tasks", study: "Study", ai: "AI", cleared: "Cleared" };
let state = null, last = "", view = "overview", picked = "", today = "", firstLoad = true, toastTimer, cleared = null;
const seen = new Set(), openGroups = new Set();

// Build elements with textContent only, so nothing in a message can run as code.
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") Object.assign(el.style, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false && kid !== "") el.append(kid);
  return el;
}
function icon(name) {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), use = document.createElementNS(ns, "use");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true"); use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}
const link = (url, text, props = {}) => url && /^https?:\/\//.test(url)
  ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer", ...props }, text) : h("span", props, text);
const iconButton = (name, label, onclick, props = {}) => h("button", { type: "button", ...props, class: `icon ${props.class || ""}`, title: label, "aria-label": label, onclick }, icon(name));

// Saved preferences may be unavailable, so never depend on them.
const pref = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* not saved */ } },
};

// ---------- dates ----------
const pad = (n) => String(n).padStart(2, "0");
const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const fromKey = (k) => { const [y, m, d] = k.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (k, n) => { const d = fromKey(k); d.setDate(d.getDate() + n); return dayKey(d); };
const clock = (d) => `${d.getHours() % 12 || 12}:${pad(d.getMinutes())} ${d.getHours() < 12 ? "AM" : "PM"}`;
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const fmt = (k, opts) => fromKey(k).toLocaleDateString("en-GB", opts).replace(",", "");
function dayName(k) {
  const now = dayKey(new Date());
  if (k === now) return "Today";
  if (k === addDays(now, 1)) return "Tomorrow";
  if (k === addDays(now, -1)) return "Yesterday";
  return fmt(k, { weekday: "short", day: "numeric", month: "short" });
}
function when(iso) {
  const d = new Date(iso), k = dayKey(d);
  return k === dayKey(new Date()) ? clock(d) : `${dayName(k)}, ${clock(d)}`;
}

// ---------- talking to the hub ----------
async function post(path, body = {}) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Hub": "1" }, body: JSON.stringify(body) });
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new Error(typeof d.detail === "string" ? d.detail : "That did not save. Try again.");
  }
  return r.json();
}
async function act(path, body, text, undo) {
  try {
    await post(path, body);
    await load();
    if (text) toast(text, undo);
  } catch (e) { await load(); toast(e.message); }
}
function toast(text, undo) {
  clearTimeout(toastTimer);
  $("toast").replaceChildren(text, ...(undo ? [h("button", { type: "button", onclick: () => { $("toast").hidden = true; undo(); } }, "Undo")] : []));
  $("toast").hidden = false;
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 8000);
}
/* study state */
let study = null, studyText = "", chosen = null, lesson = null, quiz = null;
const clear = (ids, text) => act("/api/messages/clear", { ids }, text, () => act("/api/messages/clear", { ids, on: false }));

// ---------- messages ----------
const urgent = (m) => m.priority === "high";
const verbs = { mention: "mentioned you", reply: "replied to you", direct: "messaged you" };
const minutesLeft = (m) => Math.max(1, Math.ceil((new Date(m.added_at).getTime() + state.gmail_minutes * 6e4 - Date.now()) / 6e4));
const clearsItself = (m) => m.source === "gmail" && state.gmail_minutes > 0 && !m.kept && !state.demo;

function messageRow(m, old) {
  const chat = m.kind !== "email";
  return h("article", { class: `msg${m.unread ? "" : " read"}`, "data-id": m.id },
    h("div", { class: `tile ${m.source}`, title: SOURCES[m.source] }, icon(chat ? "chat" : "mail")),
    h("div", { class: "line" }, h("span", { class: "who" }, m.sender), chat && h("span", { class: "soft" }, verbs[m.kind] + (m.place ? ` in ${m.place}` : ""))),
    h("time", { datetime: m.received_at }, when(m.received_at)),
    h("div", { class: "body" },
      link(m.url, m.action || m.subject || m.body.slice(0, 120) || "Open message", { class: "subject" }),
      (m.action || m.subject) && h("p", { class: "text" }, m.action && m.subject ? `${m.subject}. ${m.body}` : m.body),
      h("p", { class: "meta" },
        m.deadline && h("span", { class: "due" }, `Due ${m.deadline.replace(/^T(?=oday|omorrow)/, "t")}`),
        m.ai === "unprocessed" && h("span", {}, "Not analysed"),
        old && h("span", {}, `Cleared ${when(m.cleared_at || m.received_at)}`),
        !old && clearsItself(m) && h("span", {}, `Clears in ${minutesLeft(m)} min`))),
    h("div", { class: "acts" }, old
      ? iconButton("back", "Put back on the dashboard", async () => { await act("/api/messages/clear", { ids: [m.id], on: false }, "Message is back on the dashboard."); drawCleared(); })
      : [
        m.source === "gmail" && state.gmail_minutes > 0 && iconButton("pin", m.kept ? "Kept. Press to let it clear" : "Keep on the dashboard", () => act("/api/messages/keep", { id: m.id, on: !m.kept }), { class: m.kept ? "on" : "", "aria-pressed": String(!!m.kept), "data-key": `keep:${m.id}` }),
        iconButton("mute", `Mute ${m.sender}`, () => act("/api/mute", { id: m.sender_id }, `${m.sender} is muted in the hub.`, () => act("/api/mute", { id: m.sender_id, on: false })), { "data-key": `mute:${m.id}` }),
        iconButton("check", "Clear", () => clear([m.id], "Message cleared."), { "data-key": `done:${m.id}` }),
      ]));
}
function drawInbox() {
  const all = state.messages, rest = all.filter((m) => !urgent(m));
  const blocks = [
    ["urgent", "Needs you soon", all.filter(urgent), ""],
    ["", "Telegram", rest.filter((m) => m.source === "telegram"), ""],
    ["", "Outlook", rest.filter((m) => m.source === "outlook"), ""],
    ["", "Gmail", rest.filter((m) => m.source === "gmail"), state.gmail_minutes ? `Clears itself after ${state.gmail_minutes} minutes` : ""],
  ].filter((b) => b[2].length);
  if (!blocks.length) {
    const on = state.demo || state.connections.some((c) => ["ok", "error", "waiting"].includes(c.state) && !["AI", "Phone alerts", "eLearning"].includes(c.name) && !c.detail.startsWith("AI for"));
    $("inbox").replaceChildren(h("div", { class: "empty big" }, on
      ? [h("h2", {}, "You are all caught up"), "New email, mentions and replies will show up here."]
      : [h("h2", {}, "Nothing is connected yet"), "Connect your mail and Telegram to see who is trying to reach you.", h("br"), h("button", { type: "button", class: "primary", onclick: openConnections }, "Open connections")]));
    return;
  }
  $("inbox").replaceChildren(...blocks.map(([cls, name, list, note]) => h("section", { class: `block ${cls}` },
    h("div", { class: "head" }, h("h2", {}, name, h("span", {}, String(list.length))), h("span", { class: "soft" }, note),
      h("button", { type: "button", class: "link", "data-key": `all:${name}`, "aria-label": `Clear all in ${name}`, onclick: () => clear(list.map((m) => m.id), `${plural(list.length, "message")} cleared.`) }, "Clear all")),
    list.map((m) => messageRow(m)))));
}
async function drawCleared() {
  if (view !== "cleared") return;
  try { cleared = await fetch("/api/cleared").then((r) => r.json()); } catch { return; }
  $("cleared").replaceChildren(...(cleared.length ? [h("section", { class: "block" }, cleared.map((m) => messageRow(m, true)))]
    : [h("div", { class: "empty big" }, h("h2", {}, "Nothing cleared"), "Messages you clear stay here for 14 days, in case you want one back.")]));
}
function reveal(m) {
  if (view !== "overview" && view !== "inbox") location.hash = "inbox";
  setTimeout(() => {
    const el = [...document.querySelectorAll("#inbox .msg")].find((n) => n.dataset.id === m.id);
    if (!el) return;
    el.classList.add("lit");
    el.scrollIntoView({ block: "center" });
    setTimeout(() => el.classList.remove("lit"), 2500);
  }, 50);
}

// ---------- calendar ----------
function eventDays(e) { // first and last local day, inclusive
  if (e.all_day) return [e.start, addDays(e.end, -1)];
  const end = new Date(e.end), start = new Date(e.start);
  return [dayKey(start), dayKey(end > start ? new Date(end - 1) : end)];
}
const on = (k) => state.events.filter((e) => { const [a, b] = eventDays(e); return a <= k && b >= k; })
  .sort((a, b) => b.all_day - a.all_day || a.start.localeCompare(b.start));
function eventRow(e, k) {
  const now = new Date(), start = new Date(e.start), end = new Date(e.end);
  const past = e.all_day ? eventDays(e)[1] < dayKey(now) : end < now, live = !e.all_day && start <= now && end > now;
  const begins = !e.all_day && eventDays(e)[0] === k;
  return h("div", { class: `ev${past ? " past" : ""}` },
    h("div", { class: "when" }, e.all_day || !begins ? "All day" : clock(start), begins && h("small", {}, `to ${clock(end)}`)),
    h("div", {}, link(e.url, e.title, { class: "what" }), live && h("span", { class: "now" }, "Now"),
      h("div", { class: "soft" }, [e.location, e.calendar].filter((t) => t && t !== "Calendar 1").join(", "))));
}
function drawCalendar() {
  const now = dayKey(new Date()), days = Array.from({ length: 7 }, (_, i) => addDays(now, i));
  if (!days.includes(picked)) picked = now;
  $("cal-range").textContent = `${fmt(days[0], { day: "numeric", month: "short" })} to ${fmt(days[6], { day: "numeric", month: "short" })}`;
  const linked = state.demo || state.events.length || state.connections.some((c) => c.state !== "off" && (c.provider || c.detail === "Calendar link"));
  if (!linked) { $("calendar").replaceChildren(h("p", { class: "empty" }, "No calendar is connected yet. Add one in Connections.")); return; }
  if (view === "calendar") {
    $("calendar").replaceChildren(h("div", { class: "days" }, days.map((k) => h("section", {},
      h("h3", {}, ["Today", "Tomorrow"].includes(dayName(k)) ? `${dayName(k)}, ${fmt(k, { weekday: "long" })}` : fmt(k, { weekday: "long", day: "numeric", month: "short" })),
      on(k).length ? on(k).map((e) => eventRow(e, k)) : h("p", { class: "soft" }, "Nothing scheduled")))));
    return;
  }
  const list = on(picked), label = dayName(picked);
  $("calendar").replaceChildren(
    h("div", { class: "week", role: "group", "aria-label": "Pick a day" }, days.map((k) => {
      const n = on(k).length;
      return h("button", { type: "button", class: n ? "has" : "", "data-key": `day:${k}`, "aria-pressed": String(k === picked), "aria-label": `${fmt(k, { weekday: "long", day: "numeric", month: "long" })}, ${n ? plural(n, "event") : "no events"}`, onclick: () => { picked = k; draw(); } },
        h("small", {}, fmt(k, { weekday: "short" })), h("b", {}, String(fromKey(k).getDate())), h("i"));
    })),
    ...(list.length ? list.map((e) => eventRow(e, picked)) : [h("p", { class: "empty" }, `Nothing scheduled ${/^To/.test(label) ? label.toLowerCase() : `on ${label}`}.`)]));
}

// ---------- tasks ----------
function drawTasks() {
  const groups = new Map(), key = dayKey(new Date());
  for (const t of state.tasks) {
    const id = t.source === "hub" ? t.project : `${t.project} ${t.source}`;
    if (!groups.has(id)) groups.set(id, { name: t.project, list: [] });
    groups.get(id).list.push(t);
  }
  $("projects").replaceChildren(...[...new Set(state.tasks.filter((t) => t.source === "hub").map((t) => t.project))].map((p) => h("option", { value: p })));
  if (!groups.size) { $("tasks").replaceChildren(h("p", { class: "empty" }, "No tasks yet. Add your first one above.")); return; }
  const soonest = (g) => g.list.filter((t) => !t.done && t.due).map((t) => t.due).sort()[0] || "9999";
  $("tasks").replaceChildren(...[...groups].sort((a, b) => soonest(a[1]).localeCompare(soonest(b[1]))).map(([id, g]) => {
    const done = g.list.filter((t) => t.done).length, hub = g.list[0].source === "hub", open = openGroups.has(id);
    const shown = g.list.filter((t) => open || !t.done).sort((a, b) => a.done - b.done || (a.due || "9999").localeCompare(b.due || "9999"));
    const count = `${done} of ${g.list.length} done`;
    return h("section", { class: "group" },
      h("div", { class: "title" }, h("h3", {}, g.name),
        !hub ? h("span", { class: "soft" }, g.list[0].source === "google" ? "Google Tasks" : "To Do")
          : done ? h("button", { type: "button", class: "soft", "data-key": `group:${id}`, "aria-expanded": String(open), title: open ? "Hide finished tasks" : "Show finished tasks", onclick: () => { open ? openGroups.delete(id) : openGroups.add(id); draw(); } }, count)
            : h("span", { class: "soft" }, count)),
      hub && h("div", { class: "bar" }, h("i", { style: { width: `${(done / g.list.length) * 100}%` } })),
      shown.map((t) => {
        const late = t.due && t.due < key && !t.done;
        const due = t.due && h("span", { class: "due" + (late ? " late" : "") }, late ? `Late, ${dayName(t.due)}` : dayName(t.due));
        if (!hub) return h("div", { class: "task" }, link(t.url, t.title, { class: "label" }), due);
        const box = h("input", { type: "checkbox", id: `t-${t.id}`, "data-key": `task:${t.id}`, onchange: (ev) => act("/api/tasks/done", { id: t.id, on: ev.target.checked }) });
        box.checked = !!t.done;
        return h("div", { class: "task" + (t.done ? " done" : "") }, box, h("label", { for: `t-${t.id}` }, t.title), due,
          iconButton("close", `Delete ${t.title}`, () => act("/api/tasks/delete", { id: t.id }, "Task deleted.", () => act("/api/tasks", { title: t.title, project: t.project, due: t.due || null }))));
      }));
  }));
}

// ---------- study ----------
let tab = "", live = null, page = null; // page: which PDF of the lesson is open, when it has several
const waiting = (l) => l.is_new && !l.studied;
const busy = (l) => l.status === "queued" || l.status === "working";
const note = (l) => l.want ? "Fetching from eLearning" : busy(l) ? (l.status === "working" ? `${study.ai} is reading it` : study.ai_ok ? "In line" : `Waiting for ${study.ai || "an AI"}`)
  : l.status === "failed" ? "Needs another try" : l.total ? `Quiz: ${l.score} of ${l.total}` : l.studied ? "Studied" : l.status === "ready" ? "Summary and quiz" : "";
const KIND = { assign: "Assignment", quiz: "Test", forum: "Forum", url: "Link", resource: "File", folder: "Folder", page: "Page", bigbluebuttonbn: "Meeting", choice: "Poll", feedback: "Survey" };
const extension = () => document.documentElement.dataset.hubSync;
const courseOf = (l) => study.courses.find((c) => c.id === l.course_id);
// Asks the browser extension to look now. full also re-reads the course outlines.
const askSync = (full) => window.postMessage({ unifiedHub: "sync", full }, location.origin);

async function loadStudy() {
  if (view !== "study") return;
  let text;
  try { const r = await fetch("/api/study"); if (!r.ok) return; text = await r.text(); } catch { return; }
  if (text === studyText && lesson?.id === chosen) return;
  studyText = text; study = JSON.parse(text);
  const seen = study.lessons.filter((l) => !l.removed_at);
  if (chosen === null || !seen.some((l) => l.id === chosen)) { chosen = (seen.find(waiting) || seen.find((l) => l.status === "ready") || {}).id ?? null; tab = ""; quiz = null; }
  drawLessons();
  await loadLesson();
}
async function loadLesson() {
  const row = study.lessons.find((l) => l.id === chosen);
  if (!row) { lesson = null; drawLesson(); return; }
  if (quiz && quiz.id === row.id && !quiz.over) return; // never redraw under someone who is answering
  let next;
  try { const r = await fetch(`/api/study/lesson?id=${row.id}`); if (!r.ok) return; next = await r.json(); } catch { return; }
  if (next.id !== chosen) return;
  // Redrawing would throw a reader back to page one of the PDF.
  const same = lesson && document.querySelector("#lesson .pdf") && lesson.id === next.id && JSON.stringify(lesson.files) === JSON.stringify(next.files);
  const changed = JSON.stringify(lesson) !== JSON.stringify(next);
  lesson = next;
  if (!same) drawLesson();
  else if (changed) document.querySelector("#lesson .reader-bar").replaceWith(readerBar());
}
function pickLesson(l) { chosen = l.id; quiz = null; tab = ""; page = null; $("study").classList.add("reading"); drawLessons(); loadLesson(); }
function removeLesson(l) { act("/api/study/remove", { ids: [l.id] }, `"${l.name}" removed.`, () => act("/api/study/remove", { ids: [l.id], on: false }).then(loadStudy)).then(loadStudy); }
function removeCourse(c) {
  quiz = null;
  act("/api/study/course/remove", { id: c.id }, `"${c.name}" removed.`, () => act("/api/study/course/remove", { id: c.id, on: false }).then(() => { askSync(true); loadStudy(); })).then(loadStudy);
}
async function fetchLessons(path, body) {
  try { const d = await post(path, body); if (d.fetch !== false) askSync(false); } catch (e) { toast(e.message); }
  studyText = ""; await loadStudy();
  const l = lesson;
  if (l?.want && !extension()) toast("Open the dashboard in the browser that has the extension to fetch this lesson.");
}
function drawSync() {
  const y = study.sync, on = !!y.state, bad = y.state === "signed_out" || y.state === "error";
  $("sync").replaceChildren(...[
    !on && h("p", { class: "soft" }, "eLearning is not connected."),
    on && h("p", { class: bad ? "error" : "soft" }, bad ? y.message : y.state === "busy" ? "Checking eLearning now" : `eLearning checked ${when(y.ok_at)}`),
    h("div", { class: "line" },
      !on && h("button", { type: "button", class: "primary", onclick: () => { if (extension()) { askSync(true); toast("Checking eLearning."); setTimeout(loadStudy, 3000); } else $("connect-dialog").showModal(); } }, "Connect eLearning"),
      y.state === "signed_out" && link(study.site, "Sign in to eLearning", { class: "link-out" }),
      on && y.state !== "busy" && h("button", { type: "button", class: "link", onclick: () => { if (extension()) { askSync(true); setTimeout(loadStudy, 2500); } else $("connect-dialog").showModal(); } }, "Check now")),
  ].filter(Boolean));
  $("school").href = study.site;
}
function lessonRow(l, where) {
  const on = l.id === chosen;
  return h("div", { class: "row-pick" },
    h("button", { type: "button", class: "pick", "data-key": `lesson:${l.id}${where || ""}`, "aria-pressed": String(on), onclick: () => pickLesson(l) },
      h("span", {}, l.name), waiting(l) ? h("span", { class: "new" }, "New") : h("span"), h("small", {}, [where, note(l)].filter(Boolean).join(", "))),
    iconButton("close", `Remove ${l.name}`, () => removeLesson(l)));
}
const extraRow = (l) => h("div", { class: "row-pick extra" }, link(l.url, l.name, { class: "pick" }),
  h("span", { class: "kind" }, KIND[l.kind] && !["resource", "folder", "page"].includes(l.kind) ? KIND[l.kind] : "Lab"));
function drawLessons() {
  drawSync();
  $("pick-classes").hidden = !study.courses.some((c) => c.id > 0);
  const shown = study.lessons.filter((l) => !l.removed_at), gone = study.lessons.length - shown.length + study.courses.filter((c) => c.removed_at).length;
  const picked = study.courses.filter((c) => c.watched && (c.id > 0 || shown.some((l) => l.course_id === c.id)));
  const fresh = shown.filter((l) => l.lesson && waiting(l)), out = [], open = pref.get("extras") === "on";
  if (!picked.length) out.push(h("p", { class: "empty" }, study.courses.some((c) => c.id > 0) ? "Choose the courses you want to study." : "No lessons yet. Connect eLearning, or add a file from any course."));
  if (fresh.length) out.push(h("h3", {}, "New to study"), ...fresh.map((l) => lessonRow(l, courseOf(l).name)));
  for (const c of picked) {
    const all = shown.filter((l) => l.course_id === c.id), list = all.filter((l) => l.lesson ? !waiting(l) : open);
    const missing = all.filter((l) => l.lesson && l.id > 0 && !l.files.length && !l.readable && !l.want);
    const box = h("details", { class: "course", "data-course": c.id }, h("summary", {}, h("h3", {}, c.name), h("span", { class: "soft" }, String(all.filter((l) => l.lesson).length)),
      iconButton("close", `Remove the course ${c.name}`, (e) => { e.preventDefault(); removeCourse(c); })));
    box.open = pref.get(`closed:${c.id}`) !== "yes";
    box.addEventListener("toggle", () => pref.set(`closed:${c.id}`, box.open ? "no" : "yes"));
    if (missing.length > 1) box.append(h("button", { type: "button", class: "link", onclick: () => fetchLessons("/api/study/get", { ids: missing.map((l) => l.id) }) }, `Get all ${missing.length} lesson files`));
    if (!list.length) box.append(h("p", { class: "soft" }, c.id > 0 && !c.synced_at ? "Waiting for eLearning" : all.some((l) => l.lesson) ? "Nothing else here" : "No lessons here yet"));
    let section = null;
    for (const l of list) {
      if (l.section !== section) box.append(h("p", { class: "section" }, section = l.section));
      box.append(l.lesson ? lessonRow(l) : extraRow(l));
    }
    out.push(box);
  }
  const extras = shown.filter((l) => !l.lesson).length;
  if (extras || gone) out.push(h("div", { class: "below" },
    extras > 0 && h("button", { type: "button", class: "link", "aria-pressed": String(open), onclick: () => { pref.set("extras", open ? "off" : "on"); drawLessons(); } }, open ? "Hide labs and other activities" : `Show ${plural(extras, "lab or other activity", "labs and other activities")}`),
    gone > 0 && h("button", { type: "button", class: "link", onclick: openBin }, `Removed (${gone})`)));
  const keep = document.activeElement?.dataset?.key;
  $("lessons").replaceChildren(...out);
  if (keep) [...document.querySelectorAll("#lessons [data-key]")].find((n) => n.dataset.key === keep)?.focus({ preventScroll: true });
}
const startQuiz = (l, name) => h("button", { type: "button", class: "primary", onclick: () => { leaveFull(); quiz = { id: l.id, at: 0, score: 0, answer: null, over: false }; drawLesson(); } }, name);
const writeButton = (l) => !busy(l) && !l.want && l.status !== "ready" && l.status !== "empty" && study.ai && h("button", { type: "button", class: "primary", onclick: () => { leaveFull(); tab = "summary"; drawLesson(); fetchLessons("/api/study/make", { id: l.id }); } }, l.status === "failed" ? "Try again" : "Write a summary and quiz");
const views = (tabs, shown) => h("div", { class: "views", role: "group", "aria-label": "Show" }, tabs.map(([id, name]) => h("button", { type: "button", "aria-pressed": String(shown === id), onclick: () => { if (id !== "file") leaveFull(); tab = id; drawLesson(); } }, name)));
const openPdf = (l) => l.files.find((f) => f.pdf && f.n === page) || l.files.find((f) => f.pdf);
const pdfUrl = (l, f) => `/api/study/file?id=${l.id}&n=${f.n}`;
function leaveFull() { if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); }
// The one thin row above a PDF, so the lesson gets all the room that is left.
function readerBar() {
  const l = lesson, f = openPdf(l), pdfs = l.files.filter((x) => x.pdf), full = !!document.fullscreenElement, wide = pref.get("wide") === "on";
  return h("div", { class: "reader-bar" },
    h("button", { type: "button", class: "only-small", onclick: () => $("study").classList.remove("reading") }, "All lessons"),
    !full && h("button", { type: "button", class: "list-button", "aria-pressed": String(wide), onclick: () => { pref.set("wide", wide ? "off" : "on"); $("study").classList.toggle("wide", !wide); redrawBar(".list-button"); } }, wide ? "Show list" : "Hide list"),
    h("h2", { title: l.name }, l.name),
    pdfs.length > 1 && h("select", { "aria-label": "File", onchange: (e) => { page = Number(e.target.value); drawLesson(); } }, pdfs.map((x) => h("option", { value: x.n, selected: x.n === f.n }, x.name))),
    l.files.filter((x) => !x.pdf).map((x) => h("a", { href: pdfUrl(l, x), title: x.name }, `Download ${x.name}`)),
    views([["summary", "Summary"], ["file", "Lesson"]], "file"),
    l.quiz.length > 0 && !busy(l) && startQuiz(l, l.total ? "Quiz again" : "Start quiz"),
    writeButton(l),
    h("a", { class: "button", href: pdfUrl(l, f), target: "_blank", rel: "noopener" }, "New tab"),
    document.fullscreenEnabled && h("button", { type: "button", class: "full-button", onclick: () => { if (document.fullscreenElement) leaveFull(); else $("lesson").requestFullscreen().catch(() => toast("This browser did not allow full screen.")); } }, full ? "Exit full screen" : "Full screen"));
}
function redrawBar(focus) {
  const bar = document.querySelector("#lesson .reader-bar");
  if (!bar) return;
  bar.replaceWith(readerBar());
  document.querySelector(`#lesson ${focus}`)?.focus({ preventScroll: true });
}
document.addEventListener("fullscreenchange", () => redrawBar(".full-button"));
function drawLesson() {
  const back = h("button", { type: "button", class: "only-small", onclick: () => $("study").classList.remove("reading") }, "All lessons");
  $("lesson").classList.remove("filling"); $("study").classList.remove("wide");
  if (!lesson) { $("lesson").replaceChildren(h("div", { class: "empty big" }, h("h2", {}, "Nothing open"), "Pick a lesson to read it, get a summary or take its quiz.")); return; }
  const l = lesson, working = busy(l), pdf = l.files.some((f) => f.pdf);
  if (quiz && quiz.id === l.id) { drawQuiz(back); return; }
  const has = l.files.length > 0 || l.readable, shown = !has ? "summary" : tab || (l.summary || working ? "summary" : "file");
  const tabs = [["summary", "Summary"], has && ["file", "Lesson"]].filter(Boolean);
  if (shown === "file" && pdf) {
    const f = openPdf(l);
    $("lesson").classList.add("filling");
    $("study").classList.toggle("wide", pref.get("wide") === "on");
    // Fit the page to the width, without the viewer's own side panel.
    $("lesson").replaceChildren(readerBar(), h("iframe", { class: "pdf", src: `${pdfUrl(l, f)}#navpanes=0&view=FitH`, title: f.name }));
    return;
  }
  const head = [back, h("h2", {}, l.name), h("p", { class: "soft" }, [courseOf(l)?.name, l.section].filter(Boolean).join(", ")),
    h("div", { class: "bar-actions" },
      l.quiz.length > 0 && !working && startQuiz(l, l.total ? "Take the quiz again" : `Start quiz, ${plural(l.quiz.length, "question")}`),
      writeButton(l),
      !l.want && l.id > 0 && !l.files.length && !l.readable && h("button", { type: "button", onclick: () => { tab = "file"; fetchLessons("/api/study/get", { ids: [l.id] }); } }, "Get the lesson file"),
      l.url && link(l.url, "Open on eLearning"),
      h("button", { type: "button", onclick: () => act("/api/study/studied", { id: l.id, on: !l.studied }).then(loadStudy) }, l.studied ? "Mark as not studied" : "Mark as studied"),
      !working && l.status === "ready" && study.ai && h("button", { type: "button", onclick: () => fetchLessons("/api/study/make", { id: l.id }) }, "Write again"),
      l.id > 0 && h("button", { type: "button", onclick: () => act("/api/study/treat", { id: l.id, treat: "lab" }, `"${l.name}" is now with the labs.`, () => act("/api/study/treat", { id: l.id, treat: "lesson" }).then(loadStudy)).then(loadStudy) }, "This is a lab"),
      h("button", { type: "button", onclick: () => removeLesson(l) }, "Remove")),
    tabs.length > 1 && views(tabs, shown)];
  const body = [];
  if (shown === "file") {
    for (const f of l.files) body.push(h("p", {}, f.name, " ", h("a", { href: `/api/study/file?id=${l.id}&n=${f.n}`, target: "_blank", rel: "noopener" }, "Download")));
    if (l.text) body.push(h("div", { class: "plain" }, l.text));
    else body.push(h("p", { class: "lead" }, "This file has no text to show here. Download it to open it."));
  } else {
    if (l.total) body.push(h("p", {}, `Last score: ${l.score} of ${l.total}`));
    if (l.want) body.push(h("p", { class: "lead" }, "Waiting for the browser extension to fetch this lesson from eLearning."));
    else if (working) body.push(h("p", { class: "lead" }, l.status === "working" ? `${study.ai} is working on this lesson.` : study.ai_ok ? `In line for ${study.ai}.` : study.ai_error || "Waiting for the AI."), h("div", { class: "live-here" }));
    else if (l.status === "empty") body.push(h("p", { class: "lead" }, "There is no text to read in this lesson. It may be a video, a link or a scanned file."));
    else if (l.status === "failed") body.push(h("p", { class: "lead error" }, l.error));
    else if (l.summary) {
      const s = l.summary;
      body.push(h("p", { class: "lead" }, s.summary), h("h3", {}, "Remember"), h("ul", {}, s.points.map((p) => h("li", {}, p))));
      if (s.terms.length) body.push(h("h3", {}, "Words to know"), h("dl", {}, s.terms.flatMap((t) => [h("dt", {}, t.term), h("dd", {}, t.meaning)])));
      body.push(h("p", { class: "fine" }, `${s.whole ? "" : "This lesson is very long, so only the first part was read. "}Written by ${l.made_by || "an AI"}, which can make mistakes. Check important facts in the lesson.`));
    } else body.push(h("p", { class: "lead" }, study.ai ? "No summary yet." : "Choose an AI on the AI page to get a summary and a quiz."));
  }
  $("lesson").replaceChildren(...[...head, ...body].filter(Boolean));
  $("lesson").scrollTop = 0;
  drawLiveHere();
}
function drawQuiz(back) {
  const l = lesson, q = l.quiz[quiz.at], total = l.quiz.length;
  const stop = () => { quiz = null; tab = "summary"; drawLesson(); };
  if (quiz.over) {
    const good = quiz.score / total >= 0.8;
    $("lesson").replaceChildren(back, h("h2", {}, `You got ${quiz.score} of ${total}`),
      h("p", { class: "lead" }, good ? "You know this lesson well." : "Read the summary once more, then try again."),
      h("div", { class: "bar-actions" }, h("button", { type: "button", class: good ? "" : "primary", onclick: () => { quiz = { id: l.id, at: 0, score: 0, answer: null, over: false }; drawLesson(); } }, "Take it again"),
        h("button", { type: "button", class: good ? "primary" : "", onclick: () => { stop(); studyText = ""; loadStudy(); } }, "Back to the summary")));
    return;
  }
  const done = quiz.answer !== null, right = quiz.answer === q.answer;
  const next = h("button", { type: "button", class: "primary", onclick: async () => {
    if (quiz.at + 1 < total) { quiz.at++; quiz.answer = null; drawLesson(); return; }
    quiz.over = true; drawLesson();
    try { await post("/api/study/studied", { id: l.id, on: true, score: quiz.score, total }); await load(); } catch (e) { toast(e.message); }
  } }, quiz.at + 1 < total ? "Next question" : "See your score");
  $("lesson").replaceChildren(back, h("p", { class: "soft" }, `${l.name}, question ${quiz.at + 1} of ${total}`),
    h("div", { class: "bar" }, h("i", { style: { width: `${((quiz.at + (done ? 1 : 0)) / total) * 100}%` } })),
    h("p", { class: "question" }, q.question),
    ...q.options.map((o, i) => h("button", { type: "button", class: `option${done && i === q.answer ? " right" : done && i === quiz.answer ? " wrong" : ""}`, disabled: done, onclick: () => { quiz.answer = i; if (i === q.answer) quiz.score++; drawLesson(); } }, h("b", {}, "ABCD"[i]), h("span", {}, o))),
    ...(done ? [h("p", { class: `verdict ${right ? "right" : "wrong"}`, role: "status" }, right ? "Correct" : `Not quite. The answer is ${"ABCD"[q.answer]}.`), q.why && h("p", {}, q.why), q.quote && h("blockquote", {}, `From the lesson: "${q.quote}"`)].filter(Boolean) : []),
    h("div", { class: "bar-actions" }, done && next, h("button", { type: "button", onclick: stop }, "Stop")));
  if (done) next.focus();
}
function openBin() {
  const gone = study.lessons.filter((l) => l.removed_at).sort((a, b) => b.removed_at.localeCompare(a.removed_at));
  const courses = study.courses.filter((c) => c.removed_at).sort((a, b) => b.removed_at.localeCompare(a.removed_at));
  const redo = async (path, body, text) => { await act(path, body, text); studyText = ""; await loadStudy(); openBin(); };
  $("bin-list").replaceChildren(...courses.map((c) => h("div", { class: "conn" }, h("p", {}, h("strong", {}, c.name), " ", h("span", { class: "soft" }, "Course")), h("p", { class: "soft" }, `Removed ${when(c.removed_at)}`),
    h("div", { class: "side" }, h("button", { type: "button", onclick: () => redo("/api/study/course/remove", { id: c.id, on: false }, `"${c.name}" is back.`).then(() => c.id > 0 && askSync(true)) }, "Put back"),
      h("button", { type: "button", onclick: () => { if (confirm(`Delete "${c.name}" for good, with all its lessons, summaries and scores here? Nothing changes on eLearning.`)) redo("/api/study/course/erase", { id: c.id }, "Course deleted."); } }, "Delete for good")))),
  ...(gone.length ? [
    gone.length > 1 && h("button", { type: "button", class: "link", onclick: () => redo("/api/study/remove", { ids: gone.map((l) => l.id), on: false }, `${plural(gone.length, "lesson")} put back.`) }, "Put all back"),
    ...gone.map((l) => h("div", { class: "conn" }, h("p", {}, l.name, " ", h("span", { class: "soft" }, courseOf(l)?.name)), h("p", { class: "soft" }, `Removed ${when(l.removed_at)}`),
      h("div", { class: "side" }, h("button", { type: "button", onclick: () => redo("/api/study/remove", { ids: [l.id], on: false }, `"${l.name}" is back.`) }, "Put back"),
        l.added && h("button", { type: "button", onclick: () => { if (confirm(`Delete "${l.name}" for good? You would have to add the file again.`)) redo("/api/study/erase", { id: l.id }, "Lesson deleted."); } }, "Delete for good"))))].filter(Boolean)
    : courses.length ? [] : [h("p", {}, "Nothing here.")]));
  if (!$("bin-dialog").open) $("bin-dialog").showModal();
}
function openUpload(files) {
  if (!study) return;
  const f = $("lesson-form"), mine = study.courses.filter((c) => c.watched);
  f.reset();
  $("lesson-error").hidden = true;
  f.elements.course.value = (lesson && courseOf(lesson)?.name) || mine[0]?.name || "";
  $("class-names").replaceChildren(...study.courses.map((c) => h("option", { value: c.name })));
  if (files?.length) f.elements.files.files = files;
  $("lesson-dialog").showModal();
}
async function upload(e) {
  e.preventDefault();
  const f = e.target, go = f.querySelector(".primary"), course = f.elements.course.value.trim(), problems = [];
  let added = null, n = 0;
  go.disabled = true;
  for (const file of f.elements.files.files) {
    go.textContent = `Adding ${file.name}`.slice(0, 48);
    try {
      const r = await fetch(`/api/study/upload?${new URLSearchParams({ name: file.name, course })}`, { method: "POST", headers: { "X-Hub": "1" }, body: file });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : `${file.name} could not be added.`);
      added ??= d.id; n++;
    } catch (x) { problems.push(x.message); }
  }
  go.disabled = false; go.textContent = "Add";
  if (added !== null) { chosen = added; quiz = null; tab = ""; studyText = ""; await load(); await loadStudy(); }
  if (problems.length) { $("lesson-error").textContent = problems.join(" "); $("lesson-error").hidden = false; f.elements.files.value = ""; return; }
  $("lesson-dialog").close();
  toast(`${plural(n, "lesson")} added.${study.ai ? ` ${study.ai} is writing the summary.` : ""}`);
}
function openClasses() {
  $("class-list").replaceChildren(...study.courses.filter((c) => c.id > 0).map((c) => {
    const box = h("input", { type: "checkbox", value: c.id, id: `class-${c.id}` });
    box.checked = !!c.watched;
    return h("div", { class: "class" }, box, h("label", { for: `class-${c.id}` }, c.name));
  }));
  $("class-dialog").showModal();
}

// ---------- AI ----------
let aiState = null, aiText = "", editing = "";
// The AI answers in JSON. Show the words, not the punctuation around them.
const readable = (t) => t.replace(/```\w*/g, "").replace(/\\n/g, " ").replace(/\\"/g, "\u201d").replace(/"(\w+)"\s*:\s*/g, (_, k) => `\n${k.replaceAll("_", " ")}: `)
  .replace(/[{}[\]"]/g, "").replace(/,\s*(?=\n)/g, "").replace(/\n\s*,?\s*(?=\n)/g, "").trim();
const where = (a) => h("span", { class: `where ${a.offline ? "off" : "on"}` }, a.offline ? "Offline" : "Online");
function liveBox(n) {
  const out = h("div", { class: "typing" }, readable(n.text) || "Reading");
  return [h("p", {}, h("strong", {}, n.title)), h("p", { class: "soft" }, `${n.step}. ${n.ai}, ${n.seconds} seconds so far`), out];
}
async function loadLive() {
  const here = document.querySelector(".live-here");
  if (view !== "ai" && !here) return;
  try { live = await fetch("/api/ai/live").then((r) => r.json()); } catch { return; }
  drawLiveHere();
  if (view !== "ai") return;
  $("ai-now").replaceChildren(...(live.now ? [h("div", { class: "now-box" }, liveBox(live.now))] : [h("p", { class: "soft" }, "Resting. New lessons and messages start it by themselves.")]));
  const t = $("ai-now").querySelector(".typing");
  if (t) t.scrollTop = t.scrollHeight;
  $("ai-past").replaceChildren(...(live.past.length ? [h("h3", {}, "Finished since the hub started"), ...live.past.map((p) => h("div", { class: "past" }, h("span", {}, h("strong", {}, p.title), h("br"), h("span", { class: "soft" }, `${p.result}. ${p.ai}, ${plural(p.seconds, "second")}`)), h("time", {}, when(p.at))))] : []));
}
function drawLiveHere() {
  const here = document.querySelector(".live-here"), n = live?.now;
  if (!here) return;
  here.replaceChildren(...(n && n.job === "lessons" && lesson && n.title === lesson.name ? liveBox(n).slice(1) : []));
  const t = here.querySelector(".typing");
  if (t) t.scrollTop = t.scrollHeight;
}
async function loadAi() {
  if (view !== "ai") return;
  let text;
  try { const r = await fetch("/api/ai"); if (!r.ok) return; text = await r.text(); } catch { return; }
  if (text === aiText) return;
  aiText = text; aiState = JSON.parse(text);
  const { ais: list, choice } = aiState, get = (id) => list.find((a) => a.id === id);
  $("ai-waiting").textContent = aiState.waiting ? `${plural(aiState.waiting, "lesson")} in line` : "";
  const job = (id, title, what) => {
    const a = get(choice[id]);
    const pick = h("select", { id: `job-${id}`, onchange: (e) => act("/api/ai/choose", { job: id, id: e.target.value }, e.target.value ? `${get(e.target.value).name} is now used for ${id}.` : `AI is off for ${id}.`).then(() => { aiText = ""; loadAi(); }) },
      list.map((x) => h("option", { value: x.id, selected: x.id === choice[id] }, `${x.name} (${x.offline ? "offline" : "online"})`)), h("option", { value: "", selected: !choice[id] }, "No AI"));
    return h("div", { class: "job" }, h("label", { for: `job-${id}` }, title), pick,
      h("p", { class: a && !a.offline ? "warn" : "soft" }, !a ? what.none : a.offline ? "Stays on your computer. Works without internet." : `${what.online} sent to ${new URL(a.url).hostname}.`));
  };
  $("ai-jobs").replaceChildren(job("lessons", "For lessons", { none: "No summaries or quizzes will be written.", online: "The text of your lessons is" }),
    job("messages", "For messages", { none: "Messages will have no priority or deadline.", online: "The text of your private email and Telegram messages is" }));
  $("ai-list").replaceChildren(...list.map((a) => {
    const out = h("p", { class: a.state === "error" ? "bad" : "soft" }, a.error || (a.state === "ok" ? "Working" : "Not used yet"));
    const test = h("button", { type: "button", onclick: async () => {
      test.disabled = true; out.className = "soft"; out.textContent = "Asking it a question";
      try { const d = await post("/api/ai/test", { id: a.id }); out.textContent = `It answered "${d.answer}" in ${d.seconds} seconds.`; out.className = "good"; } catch (e) { out.textContent = e.message; out.className = "bad"; }
      test.disabled = false;
    } }, "Test");
    return h("div", { class: "conn" }, h("p", {}, h("strong", {}, a.name), " ", where(a)), h("p", { class: "soft" }, a.model), out,
      h("div", { class: "side" }, test, !a.fixed && h("button", { type: "button", onclick: () => openAi(a) }, "Edit"),
        !a.fixed && h("button", { type: "button", onclick: () => { if (confirm(`Remove ${a.name}? Its key is deleted too.`)) act("/api/ai/delete", { id: a.id }, `${a.name} removed.`).then(loadAi); } }, "Remove")));
  }), ...(list.length ? [] : [h("p", { class: "empty" }, "No AI yet. Add one that runs on your computer, or an online one with your own key.")]));
}
function preset() {
  const f = $("ai-form").elements, p = aiState.presets.find((x) => x.id === f.preset.value);
  f.name.value = p.id === "other" ? "" : p.name; f.url.value = p.url; f.model.value = ""; f.key.value = "";
  $("ai-models").replaceChildren(); $("ai-note").textContent = ""; $("ai-error").hidden = true;
  $("ai-key-row").hidden = p.offline === true;
  $("ai-key-help").replaceChildren(...(p.keys ? ["Online, with your own account. The company may charge you for use. ", link(p.keys, "Get a key")] : [p.offline ? "Runs on your computer. Start the program first." : "Any AI that offers the OpenAI chat format works, on your computer or online."]));
}
function openAi(a) {
  const f = $("ai-form").elements;
  editing = a?.id || "";
  $("h-ai").textContent = a ? `Edit ${a.name}` : "Add an AI";
  $("ai-preset-row").hidden = !!a;
  f.preset.replaceChildren(...[["On your computer", true], ["Online", false], ["Other", null]].map(([label, off]) => h("optgroup", { label }, aiState.presets.filter((p) => p.offline === off).map((p) => h("option", { value: p.id }, p.name)))));
  preset();
  if (a) {
    f.name.value = a.name; f.url.value = a.url; f.model.value = a.model;
    $("ai-key-row").hidden = false;
    $("ai-key-help").textContent = a.has_key ? "A key is saved. Leave the box empty to keep it." : "Only needed if this AI asks for one.";
  }
  $("ai-dialog").showModal();
}
const aiValues = () => { const f = $("ai-form").elements; return { id: editing, name: f.name.value, url: f.url.value, model: f.model.value, key: f.key.value }; };
async function findModels() {
  $("ai-error").hidden = true; $("find-models").disabled = true; $("ai-note").textContent = "Looking";
  try {
    const { models } = await post("/api/ai/models", aiValues());
    $("ai-models").replaceChildren(...models.map((m) => h("option", { value: m })));
    $("ai-note").textContent = models.length ? `Found ${plural(models.length, "model")}. Click the Model box to choose one.` : "It has no models yet. Download one in that program first.";
    if (models.length === 1) $("ai-form").elements.model.value = models[0];
  } catch (e) { $("ai-note").textContent = ""; $("ai-error").textContent = e.message; $("ai-error").hidden = false; }
  $("find-models").disabled = false;
}

// ---------- app shortcuts ----------
const GLYPHS = [[/^mail\.google/, "mail", "gmail"], [/^outlook\./, "mail", "outlook"], [/^mail\./, "mail"], [/^calendar\./, "calendar", "calendar"],
  [/telegram\.org$|^t\.me$/, "chat", "telegram"], [/whatsapp|messenger/, "chat"], [/^to-do\.|^tasks\.|todoist/, "tasks"]];
function drawApps() {
  $("apps").replaceChildren(...state.apps.map((a) => {
    let host = "";
    try { host = new URL(a.url).hostname; } catch { /* keep the letter */ }
    const glyph = GLYPHS.find(([re]) => re.test(host));
    const mark = glyph ? icon(glyph[1]) : h("span", { class: "letter", "aria-hidden": "true" }, [...a.name][0].toUpperCase());
    if (glyph?.[2]) mark.classList.add(`k-${glyph[2]}`);
    const open = link(a.url, "", { title: `Open ${a.name}`, "data-key": `app:${a.id}` });
    open.append(mark, h("span", {}, a.name));
    return h("div", { class: "app" }, open,
      iconButton("close", `Remove ${a.name}`, () => act("/api/apps/delete", { id: a.id }, `${a.name} removed from the sidebar.`, () => act("/api/apps", { name: a.name, url: a.url }))));
  }));
}

// ---------- connections ----------
function openConnections() { drawer(false); drawConnections(); if (!$("connections").open) $("connections").showModal(); }
function drawConnections() {
  const words = { ok: "Working", error: "Problem", waiting: "Waiting", off: "Not connected" }, order = { error: 0, waiting: 1, ok: 2, off: 3 };
  const tone = { ok: "ok", error: "bad", waiting: "soft", off: "soft" };
  $("conn-list").replaceChildren(...[...state.connections].sort((a, b) => order[a.state] - order[b.state]).map((c) => h("div", { class: "conn" },
    h("p", {}, h("strong", {}, c.name), " ", h("span", { class: "soft" }, c.detail)),
    c.error && h("p", { class: c.state === "error" ? "bad" : "soft" }, c.error),
    c.at && h("p", { class: "soft" }, `Last worked ${when(c.at)}`),
    h("div", { class: "side" },
      !c.connect && h("span", { class: tone[c.state] }, words[c.state]),
      c.connect && h("a", { class: "go", href: c.connect }, c.state === "error" ? "Sign in again" : "Connect"),
      c.account && h("button", { type: "button", onclick: () => act("/api/disconnect", { provider: c.provider, account: c.account }, `${c.account} is disconnected.`) }, "Disconnect")))));
  $("mutes").replaceChildren(...(state.mutes.length ? [h("h3", {}, "Muted in the hub"), ...state.mutes.map((m) => h("div", { class: "conn" },
    h("p", {}, m.sender, " ", h("span", { class: "soft" }, SOURCES[m.source])),
    h("div", { class: "side" }, h("button", { type: "button", onclick: () => act("/api/mute", { id: m.sender_id, on: false }, `${m.sender} is no longer muted.`) }, "Unmute"))))] : []));
}

// ---------- browser alerts ----------
const canAlert = "Notification" in window;
const alertsOn = () => canAlert && Notification.permission === "granted" && pref.get("alerts") !== "off";
function drawAlerts() {
  $("alerts").hidden = !canAlert;
  $("alerts").title = $("alerts").querySelector("span").textContent = alertsOn() ? "Mute alerts" : "Turn on alerts";
}
async function toggleAlerts() {
  if (alertsOn()) pref.set("alerts", "off");
  else if (await Notification.requestPermission() === "granted") pref.set("alerts", "on");
  else toast("Your browser is blocking alerts. Allow notifications for this page in the address bar or browser settings.");
  drawAlerts();
}
function announce() {
  // Wait for the analysis before judging an email; chat messages alert at once.
  const ready = (m) => m.kind !== "email" || urgent(m) || m.ai === "unprocessed" || (m.ai === "off" && m.unread);
  for (const m of state.messages) {
    if (!ready(m) || seen.has(m.id)) continue;
    seen.add(m.id);
    if (firstLoad || state.demo || !alertsOn()) continue;
    const n = new Notification(`${m.sender} (${SOURCES[m.source]}${m.kind !== "email" && m.place ? `, ${m.place}` : ""})`, { body: m.action || m.subject || m.body.slice(0, 140), tag: m.id, icon: "/static/icon.svg" });
    n.onclick = () => { window.focus(); reveal(m); n.close(); };
  }
  firstLoad = false;
}

// ---------- page ----------
function drawer(open) { document.body.classList.toggle("drawer", open); $("scrim").hidden = !open; if (open) $("close-drawer").focus(); }
function go() {
  const next = location.hash.slice(1);
  view = next in VIEWS ? next : "overview";
  document.body.dataset.view = view;
  document.querySelectorAll("#nav a, .tabs a").forEach((a) => a.getAttribute("href") === `#${view}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  drawer(false);
  if (state) { draw(); drawCleared(); }
  studyText = aiText = ""; loadStudy(); loadAi(); loadLive();
}
function drawTop() {
  const now = new Date(), key = dayKey(now), high = state.messages.filter(urgent).length;
  const date = now.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }).replace(",", "");
  $("title").textContent = VIEWS[view] || date;
  $("clock").textContent = clock(now);
  const next = state.events.filter((e) => !e.all_day && new Date(e.start) > now && dayKey(new Date(e.start)) === key).sort((a, b) => a.start.localeCompare(b.start))[0];
  const due = state.tasks.filter((t) => !t.done && t.due && t.due <= key).length;
  $("headline").textContent = view === "cleared" ? "Messages stay here for 14 days. Nothing is deleted from your real inbox." : view !== "overview" ? date : [
    high ? `${plural(high, "message")} need${high === 1 ? "s" : ""} you soon.` : "",
    due ? `${plural(due, "task")} due.` : "",
    state.study_new ? `${plural(state.study_new, "new lesson")} to study.` : "",
    next ? `Next: ${next.title} at ${clock(new Date(next.start))}.` : "",
  ].filter(Boolean).join(" ") || "Nothing urgent right now.";
  const bad = state.connections.filter((c) => c.state === "error").length, left = state.tasks.filter((t) => !t.done).length, events = on(key).length;
  $("n-inbox").textContent = state.messages.length || "";
  $("n-calendar").textContent = events || "";
  $("n-tasks").textContent = left || "";
  $("n-study").textContent = state.study_new || "";
  $("n-ai").textContent = state.ai_busy ? "Busy" : "";
  $("n-conn").textContent = bad || "";
  $("n-conn").classList.toggle("bad", bad > 0);
  $("open-connections").title = bad ? `Connections: ${plural(bad, "problem")}` : "Connections";
  document.title = high ? `(${high}) Hub` : "Hub";
}
function draw() {
  const focus = document.activeElement?.dataset?.key;
  today = dayKey(new Date());
  drawTop(); drawInbox(); drawCalendar(); drawTasks(); drawApps();
  if ($("connections").open) drawConnections();
  if (focus) [...document.querySelectorAll("[data-key]")].find((n) => n.dataset.key === focus)?.focus({ preventScroll: true });
}
function banner(text) { $("banner").textContent = text; $("banner").hidden = !text; }
async function load() {
  try {
    const r = await fetch("/api/state");
    if (!r.ok) throw new Error();
    const next = await r.json(), { now, ...rest } = next, text = JSON.stringify(rest);
    state = next;
    banner(state.demo ? "Sample data. Set DEMO=0 in .env and run docker compose up -d to see your own." : "");
    $("refresh").querySelector("span").textContent = state.syncing ? "Refreshing" : "Refresh";
    loadStudy(); loadAi();
    if (text !== last) { last = text; draw(); announce(); drawCleared(); }
  } catch { banner("The hub is not answering. Check that Docker is running. This page reconnects by itself."); }
}

document.querySelectorAll("svg").forEach((s) => { if (!s.hasAttribute("width")) { s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); } });
addEventListener("hashchange", go);
$("open-drawer").addEventListener("click", () => drawer(true));
$("close-drawer").addEventListener("click", () => drawer(false));
$("scrim").addEventListener("click", () => drawer(false));
addEventListener("keydown", (e) => { if (e.key === "Escape") drawer(false); });
$("open-connections").addEventListener("click", () => state && openConnections());
document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));
$("pick-classes").addEventListener("click", openClasses);
$("add-ai").addEventListener("click", () => aiState && openAi());
$("ai-form").elements.preset.addEventListener("change", preset);
$("find-models").addEventListener("click", findModels);
$("ai-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try { await post("/api/ai/save", aiValues()); } catch (x) { $("ai-error").textContent = x.message; $("ai-error").hidden = false; return; }
  $("ai-form").elements.key.value = "";
  $("ai-dialog").close(); aiText = ""; await loadAi();
  toast(editing ? "AI saved." : "AI added. Press Test, then choose what to use it for.");
});
document.addEventListener("hub-sync-ready", () => { if (study) drawSync(); });
$("add-lesson").addEventListener("click", () => openUpload());
$("lesson-form").addEventListener("submit", upload);
// Dropping a file anywhere on the page would otherwise replace the dashboard with that file.
const dragsFiles = (e) => e.dataTransfer?.types.includes("Files");
addEventListener("dragover", (e) => { if (dragsFiles(e)) { e.preventDefault(); document.body.classList.toggle("dropping", view === "study"); } });
addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("dropping"); });
addEventListener("drop", (e) => { if (!dragsFiles(e)) return; e.preventDefault(); document.body.classList.remove("dropping"); if (view === "study" && !$("lesson-dialog").open) openUpload(e.dataTransfer.files); });
$("class-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ids = [...e.target.querySelectorAll("input:checked")].map((b) => Number(b.value));
  $("class-dialog").close();
  await act("/api/study/watch", { ids }, `${plural(ids.length, "course")} followed.`);
  askSync(true); studyText = ""; loadStudy(); setTimeout(loadStudy, 4000);
});
$("add-app").addEventListener("click", () => { drawer(false); $("app-form").reset(); $("app-error").hidden = true; $("app-dialog").showModal(); });
$("app-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  try {
    await post("/api/apps", { name: f.namedItem("name").value, url: f.namedItem("url").value });
    $("app-dialog").close();
    await load();
    toast("Shortcut added.");
  } catch (x) { $("app-error").textContent = x.message; $("app-error").hidden = false; }
});
$("alerts").addEventListener("click", toggleAlerts);
$("refresh").addEventListener("click", async () => {
  $("refresh").querySelector("span").textContent = "Refreshing";
  try { await post("/api/sync"); } catch { /* load() reports it */ }
  setTimeout(load, 1500); setTimeout(load, 5000);
});
$("add").addEventListener("input", () => $("add").classList.toggle("open", !!$("add").elements.title.value));
$("add").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, title = f.elements.title.value.trim();
  if (!title) return;
  act("/api/tasks", { title, project: f.elements.project.value.trim(), due: f.elements.due.value || null });
  f.elements.title.value = ""; f.elements.due.value = ""; f.classList.remove("open"); f.elements.title.focus();
});
drawAlerts();
go();
load();
setInterval(load, 15000);
setInterval(() => { if (study && (study.sync.state === "busy" || study.lessons.some((l) => l.want || busy(l)))) loadStudy(); }, 3000);
setInterval(loadLive, 1000);
setInterval(() => { if (!state) return; if (today !== dayKey(new Date())) { picked = ""; draw(); } else { drawTop(); drawInbox(); drawCalendar(); } }, 30000);
