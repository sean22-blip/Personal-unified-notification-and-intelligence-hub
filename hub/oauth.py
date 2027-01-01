"""Browser sign-in for Google and Microsoft (authorization code + PKCE). Read-only scopes."""
import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

from . import config

PROVIDERS = {
    "google": {
        "auth": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "me": "https://openidconnect.googleapis.com/v1/userinfo",
        "scope": "openid email https://www.googleapis.com/auth/gmail.readonly "
                 "https://www.googleapis.com/auth/calendar.readonly "
                 "https://www.googleapis.com/auth/tasks.readonly",
        "extra": {"access_type": "offline", "prompt": "consent select_account"},
    },
    "microsoft": {
        "auth": f"https://login.microsoftonline.com/{config.MICROSOFT_TENANT}/oauth2/v2.0/authorize",
        "token": f"https://login.microsoftonline.com/{config.MICROSOFT_TENANT}/oauth2/v2.0/token",
        "me": "https://graph.microsoft.com/v1.0/me",
        "scope": "offline_access User.Read Mail.Read Calendars.Read Tasks.Read",
        "extra": {"prompt": "select_account"},
    },
}


class SignInNeeded(Exception):
    pass


class OAuth:
    def __init__(self, store, http):
        self.store, self.http, self.pending = store, http, {}

    @staticmethod
    def client(provider):
        if provider == "google":
            return {"client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET}
        return {"client_id": config.MICROSOFT_CLIENT_ID}

    def configured(self, provider):
        return all(self.client(provider).values())

    @staticmethod
    def redirect_uri(provider):
        return f"{config.BASE_URL}/auth/{provider}/callback"

    def accounts(self, provider):
        return list(self.store.get(f"accounts:{provider}", {}))

    def start(self, provider):
        p = PROVIDERS[provider]
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        cutoff = time.time() - 900
        self.pending = {k: v for k, v in self.pending.items() if v[2] > cutoff}
        self.pending[state] = (provider, verifier, time.time())
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return p["auth"] + "?" + urlencode({
            "client_id": self.client(provider)["client_id"], "response_type": "code",
            "redirect_uri": self.redirect_uri(provider), "scope": p["scope"], "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", **p["extra"]})

    async def finish(self, provider, code, state):
        saved = self.pending.pop(state, None)
        if not saved or saved[0] != provider or saved[2] < time.time() - 900:
            raise SignInNeeded("This sign-in has expired. Start it again from the dashboard.")
        p = PROVIDERS[provider]
        r = await self.http.post(p["token"], data={
            **self.client(provider), "grant_type": "authorization_code", "code": code,
            "redirect_uri": self.redirect_uri(provider), "code_verifier": saved[1]})
        tok = self._json(r)
        me = await self.http.get(p["me"], headers={"Authorization": "Bearer " + tok["access_token"]})
        me.raise_for_status()
        who = me.json()
        account = (who.get("email") or who.get("mail") or who.get("userPrincipalName") or who["id"]).lower()
        self._save(provider, account, tok)
        return account

    @staticmethod
    def _json(r):
        data = r.json() if r.content else {}
        if r.status_code >= 400 or "access_token" not in data:
            why = str(data.get("error_description") or data.get("error") or r.status_code).splitlines()[0]
            if data.get("error") in ("invalid_grant", "interaction_required", "consent_required"):
                raise SignInNeeded("Sign in again. The saved access has expired or was removed.")
            raise RuntimeError(f"Sign-in was refused: {why[:200]}")
        return data

    def _save(self, provider, account, tok):
        accounts = self.store.get(f"accounts:{provider}", {})
        old = accounts.get(account, {})
        accounts[account] = {
            "access": tok["access_token"],
            "refresh": tok.get("refresh_token") or old.get("refresh"),
            "expires": time.time() + int(tok.get("expires_in", 3600)) - 120}
        self.store.set(f"accounts:{provider}", accounts)

    def remove(self, provider, account):
        accounts = self.store.get(f"accounts:{provider}", {})
        accounts.pop(account, None)
        self.store.set(f"accounts:{provider}", accounts)
        self.store.drop_feeds(f"{provider}:{account}:")

    async def access(self, provider, account):
        t = self.store.get(f"accounts:{provider}", {}).get(account)
        if not t:
            raise SignInNeeded("Not signed in.")
        if t["expires"] > time.time():
            return t["access"]
        if not t.get("refresh"):
            raise SignInNeeded("Sign in again. The saved access has expired.")
        r = await self.http.post(PROVIDERS[provider]["token"], data={
            **self.client(provider), "grant_type": "refresh_token", "refresh_token": t["refresh"]})
        tok = self._json(r)
        self._save(provider, account, tok)
        return tok["access_token"]
