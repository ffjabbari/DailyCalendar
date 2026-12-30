"""Google Calendar through its REST API with the suite's shared Google connection. Standard library only; the HTTP call is passed in,
so tests use a fake Google."""
from __future__ import annotations
import json
import time
import urllib.error
import urllib.parse
import urllib.request
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (a URL)
API = "https://www.googleapis.com/calendar/v3"
SCOPE_HINT = "Google Calendar isn't allowed yet: enable the Google Calendar API in your Google project, then click Connect Google again in DailyDocuments"


class GoogleError(RuntimeError):
    pass


def http(method: str, url: str, headers: dict | None = None, body: bytes | None = None, timeout: int = 20) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})  # noqa: S310 (https Google URLs only)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (TimeoutError, urllib.error.URLError, OSError):
        return 599, b'{"error": {"message": "Google did not answer in time"}}'


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


class Calendar:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str, call=http):
        self.cid, self.secret, self.refresh, self.call = client_id, client_secret, refresh_token, call
        self._token, self._exp = "", 0.0

    def token(self) -> str:
        if self._token and time.time() < self._exp - 60:
            return self._token
        st, b = self.call("POST", TOKEN_URL, {"content-type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(
            {"client_id": self.cid, "client_secret": self.secret, "refresh_token": self.refresh, "grant_type": "refresh_token"}).encode())
        data = json.loads(b or b"{}")
        if st != 200:
            raise GoogleError("Google access was revoked or expired: click Connect Google again in DailyDocuments")
        self._token, self._exp = data["access_token"], time.time() + int(data.get("expires_in", 3600))
        return self._token

    def req(self, method: str, path: str, params: dict | None = None, body=None):
        url = f"{API}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
        data = None if body is None else json.dumps(body).encode()
        st, b = self.call(method, url, {"authorization": f"Bearer {self.token()}", **({"content-type": "application/json"} if data else {})}, data)
        if st >= 400:
            try:
                msg = json.loads(b)["error"]["message"]
            except Exception:  # noqa: BLE001
                msg = b[:200].decode(errors="replace")
            if st == 403 and "scope" in msg.lower():
                raise GoogleError(SCOPE_HINT)
            if st == 403 and "has not been used" in msg:
                raise GoogleError(SCOPE_HINT)
            raise GoogleError(f"Google {st}: {msg}")
        return json.loads(b) if b else {}

    def calendars(self) -> list[dict]:
        r = self.req("GET", "/users/me/calendarList", {"minAccessRole": "reader", "fields": "items(id,summary,primary,selected,accessRole,backgroundColor)"})
        return [c for c in r.get("items", []) if c.get("selected") or c.get("primary")]

    def events(self, cal_id: str, time_min: str, time_max: str, limit: int = 250) -> list[dict]:
        r = self.req("GET", f"/calendars/{q(cal_id)}/events", {"timeMin": time_min, "timeMax": time_max, "singleEvents": "true", "orderBy": "startTime",
                                                               "maxResults": str(limit), "timeZone": "America/Chicago"})
        return r.get("items", [])

    def get(self, cal_id: str, event_id: str) -> dict:
        return self.req("GET", f"/calendars/{q(cal_id)}/events/{q(event_id)}")

    def insert(self, cal_id: str, body: dict, notify: bool) -> dict:
        return self.req("POST", f"/calendars/{q(cal_id)}/events", {"sendUpdates": "all" if notify else "none", "supportsAttachments": "true"}, body)

    def patch(self, cal_id: str, event_id: str, body: dict, notify: bool) -> dict:
        return self.req("PATCH", f"/calendars/{q(cal_id)}/events/{q(event_id)}", {"sendUpdates": "all" if notify else "none", "supportsAttachments": "true"}, body)

    def delete(self, cal_id: str, event_id: str, notify: bool) -> None:
        self.req("DELETE", f"/calendars/{q(cal_id)}/events/{q(event_id)}", {"sendUpdates": "all" if notify else "none"})

    def busy(self, cal_ids: list[str], time_min: str, time_max: str) -> list[tuple[str, str]]:
        r = self.req("POST", "/freeBusy", body={"timeMin": time_min, "timeMax": time_max, "timeZone": "America/Chicago", "items": [{"id": c} for c in cal_ids]})
        return sorted((b["start"], b["end"]) for c in r.get("calendars", {}).values() for b in c.get("busy", []))
