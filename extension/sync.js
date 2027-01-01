// Reads eLearning with your normal sign-in and hands what it finds to the hub on this computer.
// It only ever reads: course lists, course outlines, and the files of lessons the hub asks for.
"use strict";
const SITE = "https://elearning.cadt.edu.kh";
const EVERY = 30; // minutes
const PAUSE = 700; // ms between files, to go easy on the school's server

class SignedOut extends Error {}
class HubAway extends Error {}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- the hub ----------
async function hub(path, body, raw) {
  const { origin } = await chrome.storage.local.get({ origin: "http://localhost:8000" });
  let r;
  try {
    r = await fetch(origin + path, {
      method: body === undefined ? "GET" : "POST", credentials: "omit",
      headers: { "X-Hub": "1", ...(body === undefined || raw ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    });
  } catch { throw new HubAway(); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `The hub answered ${r.status}.`);
  return r.json();
}
const report = (state, message = "") => hub("/api/bridge/report", { state, message: message.slice(0, 300), version: chrome.runtime.getManifest().version });

// ---------- eLearning ----------
async function get(url) {
  const r = await fetch(new URL(url, SITE), { credentials: "include", cache: "no-store" });
  const at = new URL(r.url);
  if (at.origin !== SITE || at.pathname.startsWith("/login/") || at.pathname.startsWith("/auth/")) throw new SignedOut();
  if (!r.ok) throw new Error(`eLearning answered ${r.status}.`);
  return r;
}
// Moodle's own read-only functions, the ones its pages use to list courses and lessons.
async function ask(key, name, args) {
  const r = await fetch(`${SITE}/lib/ajax/service.php?sesskey=${encodeURIComponent(key)}&info=${name}`, {
    method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify([{ index: 0, methodname: name, args }]),
  });
  const data = await r.json(), one = Array.isArray(data) ? data[0] : data;
  if (!one || one.error) {
    const code = one?.exception?.errorcode || one?.errorcode || "";
    if (/login|sesskey/.test(code)) throw new SignedOut();
    throw new Error(one?.exception?.message || one?.error || "eLearning sent something unexpected.");
  }
  return one.data;
}
async function sessionKey() {
  const html = await (await get("/my/courses.php")).text(), key = html.match(/"sesskey":"([^"]+)"/);
  if (!key || /<body[^>]*class="[^"]*\bnotloggedin\b/.test(html)) throw new SignedOut();
  return key[1];
}
async function courses(key) {
  const d = await ask(key, "core_course_get_enrolled_courses_by_timeline_classification", { offset: 0, limit: 0, classification: "all", sort: "fullname" });
  return d.courses.map((c) => ({ id: Number(c.id), name: String(c.fullname || c.shortname || "Course").slice(0, 500) }));
}
async function outline(key, id) {
  try {
    const d = await hub(`/api/bridge/outline?course=${id}&format=state`, await ask(key, "core_courseformat_get_state", { courseid: id }), true);
    if (d.items) return;
  } catch (e) { if (e instanceof SignedOut || e instanceof HubAway) throw e; } // older sites do not have it
  await hub(`/api/bridge/outline?course=${id}&format=page`, await (await get(`/course/view.php?id=${id}`)).text(), true);
}

// ---------- files ----------
const isPage = (r) => (r.headers.get("content-type") || "").includes("text/html");
function nameOf(url) {
  const last = new URL(url).pathname.split("/").pop();
  try { return decodeURIComponent(last) || "file"; } catch { return last || "file"; }
}
function links(html, part) {
  const found = html.replaceAll("&amp;", "&").match(new RegExp(`${SITE.replaceAll(".", "\\.")}/pluginfile\\.php/\\d+/${part}/content/[^"'<>\\s]+`, "g")) || [];
  const seen = new Map(); // the same file is often linked twice, once as a download
  for (const u of found) seen.set(u.split("?")[0], u.split("?")[0]);
  return [...seen.values()];
}
async function lesson(l) {
  const give = (name, data, first) => hub(`/api/bridge/file?${new URLSearchParams({ lesson: l.id, name, first })}`, data, true);
  if (l.kind === "page") return give("page.html", await (await get(`/mod/page/view.php?id=${l.id}`)).blob(), true);
  if (l.kind === "folder") {
    const all = links(await (await get(`/mod/folder/view.php?id=${l.id}`)).text(), "mod_folder").slice(0, 30);
    if (!all.length) throw new Error("This folder is empty.");
    for (let i = 0; i < all.length; i++) { await give(nameOf(all[i]), await (await get(all[i])).blob(), i === 0); await sleep(PAUSE); }
    return;
  }
  let r = await get(`/mod/resource/view.php?id=${l.id}&redirect=1`);
  if (isPage(r)) { // some files open inside a Moodle page
    const [file] = links(await r.text(), "mod_resource");
    if (!file) throw new Error("No file found in this lesson.");
    r = await get(file);
  }
  await give(nameOf(r.url), await r.blob(), true);
}

// ---------- one check ----------
let running = null, again = null;
async function check(full) {
  if (!(await hub("/healthz")).ok) throw new HubAway();
  await chrome.action.setBadgeText({ text: "..." });
  await report("busy", "Checking eLearning");
  if (full) {
    const key = await sessionKey(), { watched } = await hub("/api/bridge/courses", { courses: await courses(key) });
    for (const id of watched) { await outline(key, id); await sleep(200); }
  }
  const tried = new Set();
  for (;;) { // the hub may ask for more while this runs
    const next = (await hub("/api/bridge/wanted")).lessons.find((l) => !tried.has(l.id));
    if (!next) break;
    tried.add(next.id);
    let error = "";
    try { await lesson(next); } catch (e) { if (e instanceof SignedOut || e instanceof HubAway) throw e; error = e.message || "Could not fetch this lesson."; }
    await hub("/api/bridge/finish", { lesson: next.id, error });
    await sleep(PAUSE);
  }
  await report("ok");
  await chrome.action.setBadgeText({ text: "" });
}
function sync(full) {
  if (running) { again = again || full; return running; }
  // Browsers stop idle extensions after 30 seconds. A tiny call now and then keeps a long download alive.
  const alive = setInterval(() => chrome.runtime.getPlatformInfo(() => {}), 20000);
  running = check(full).catch(async (e) => {
    if (e instanceof HubAway) { // the hub is still starting: look again soon
      await chrome.action.setBadgeText({ text: "" });
      await chrome.alarms.create("soon", { delayInMinutes: 1 });
      return;
    }
    const out = e instanceof SignedOut;
    await chrome.action.setBadgeText({ text: "!" });
    await report(out ? "signed_out" : "error", out ? "You are signed out of eLearning. Sign in there, then press Check now."
      : e instanceof TypeError ? "Could not reach eLearning. Check your internet, or sign in to eLearning again." : e.message).catch(() => {});
  }).finally(() => {
    clearInterval(alive);
    running = null;
    if (again !== null) { const f = again; again = null; sync(f); }
  });
  return running;
}

// ---------- when to check ----------
const plan = () => chrome.alarms.create("regular", { periodInMinutes: EVERY });
chrome.runtime.onInstalled.addListener(() => { plan(); sync(true); });
chrome.runtime.onStartup.addListener(() => { plan(); sync(true); });
chrome.alarms.onAlarm.addListener(() => sync(true));
chrome.action.onClicked.addListener(() => sync(true));
chrome.runtime.onMessage.addListener((m, from) => {
  // Only the dashboard on this computer may ask, and it may only name itself.
  if (from.id !== chrome.runtime.id || !/^http:\/\/localhost(:\d+)?$/.test(m.origin || "") || !from.url?.startsWith(m.origin + "/")) return;
  chrome.storage.local.set({ origin: m.origin }).then(() => { if (m.type === "sync") sync(m.full); });
});
