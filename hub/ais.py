"""The AIs you can choose from: on this computer (offline) or online. All speak the same chat format."""
import ipaddress
import re
import secrets
from urllib.parse import urlsplit, urlunsplit

from . import config

HOST = "host.docker.internal"  # how the container reaches programs on your computer
PRESETS = [
    {"id": "ollama", "name": "Ollama", "url": f"http://{HOST}:11434/v1", "keys": ""},
    {"id": "lmstudio", "name": "LM Studio", "url": f"http://{HOST}:1234/v1", "keys": ""},
    {"id": "llama", "name": "Another llama.cpp server", "url": f"http://{HOST}:8081/v1", "keys": ""},
    {"id": "gemini", "name": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai",
     "keys": "https://aistudio.google.com/apikey"},
    {"id": "openai", "name": "OpenAI", "url": "https://api.openai.com/v1", "keys": "https://platform.openai.com/api-keys"},
    {"id": "claude", "name": "Claude", "url": "https://api.anthropic.com/v1", "keys": "https://platform.claude.com/settings/keys"},
    {"id": "openrouter", "name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "keys": "https://openrouter.ai/keys"},
    {"id": "groq", "name": "Groq", "url": "https://api.groq.com/openai/v1", "keys": "https://console.groq.com/keys"},
    {"id": "other", "name": "Something else", "url": "", "keys": ""},
]
JOBS = ("lessons", "messages")


def offline(url):
    """True when the address is this computer or the home network, so nothing goes online."""
    host = (urlsplit(url).hostname or "").lower()
    if host == HOST or host == "localhost" or host.endswith(".local"):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def clean_url(url):
    """Accept what people paste. Returns the base address, or raises ValueError."""
    url = url.strip()
    if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = ("http://" if re.match(r"(localhost|127\.|\d+\.\d+\.)", url) else "https://") + url
    p = urlsplit(url)
    host, port = p.hostname, p.port
    if p.scheme not in ("http", "https") or not host or p.username:
        raise ValueError("Use an address that starts with http or https.")
    if host in ("localhost", "127.0.0.1", "::1"):
        host = HOST  # inside the container, localhost would be the container itself
    path = re.sub(r"/(chat/completions|models)/?$", "", p.path).rstrip("/")
    clean = urlunsplit((p.scheme, host + (f":{port}" if port else ""), path, "", ""))
    if p.scheme == "http" and not offline(clean):
        raise ValueError("Use https for an online AI, so your key stays private.")
    return clean


def every(store):
    env = [{"id": "bonsai", "name": "Bonsai 2", "url": config.AI_URL, "model": config.AI_MODEL, "key": "", "fixed": True}] \
        if config.AI_URL else []
    return env + store.get("ais", [])


def find(store, ai_id):
    return next((a for a in every(store) if a["id"] == ai_id), None)


def choices(store):
    first = "bonsai" if config.AI_URL else ""
    return {job: store.get("ai_choice", {}).get(job, first) for job in JOBS}


def choose(store, job):
    """The AI picked for a job, or None when it is off."""
    return find(store, choices(store)[job])


def public(a):
    """Never includes the key."""
    return {"id": a["id"], "name": a["name"], "url": a["url"], "model": a["model"], "has_key": bool(a.get("key")),
            "offline": offline(a["url"]), "fixed": bool(a.get("fixed"))}


def save(store, name, url, model, key, ai_id=""):
    saved, url = store.get("ais", []), clean_url(url)
    old = next((a for a in saved if a["id"] == ai_id), None)
    if old and not key and urlsplit(old["url"]).netloc == urlsplit(url).netloc:
        key = old["key"]  # a blank box keeps the key, but never for a different website
    new = {"id": old["id"] if old else secrets.token_hex(5), "name": name.strip(), "url": url, "model": model.strip(), "key": key.strip()}
    store.set("ais", [new if a is old else a for a in saved] if old else saved + [new])
    return new


def delete(store, ai_id):
    store.set("ais", [a for a in store.get("ais", []) if a["id"] != ai_id])
    now = choices(store)
    first = "bonsai" if config.AI_URL else ""
    store.set("ai_choice", {j: (first if v == ai_id else v) for j, v in now.items()})


def headers(a):
    if not a.get("key"):
        return {}
    h = {"Authorization": f"Bearer {a['key']}"}
    if urlsplit(a["url"]).hostname == "api.anthropic.com":  # its model list uses its own header names
        h |= {"x-api-key": a["key"], "anthropic-version": "2023-06-01"}
    return h
