"""Lambda entry points: the API (behind the website's sign-in), the inbox (a meeting found in a note is added), the briefer (every 5
minutes: an iPhone briefing 10 minutes before each event) and the morning digest (a dailytask/1 task). Plain functions take their
dependencies, so tests run them directly. Google Calendar is the record: events are read live, never stored.
"""
from __future__ import annotations
import base64
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from dailycalendar import agent
from dailycalendar.agent import TZ, end_of, local, start_of
from dailycalendar.gcal import Calendar, GoogleError
API_PREFIX = "/docs2/dailycalendar/api"
SITE = "https://ffjconsultingllc.com"
OWNER = {"fred", "jabbari", "ffjabbari"}  # Fred's own names never count as a match (they are on half his files)
STOP = {"invite", "reoccuring", "recurring", "every", "with", "about", "meeting", "call", "sync", "from", "that", "this", "the", "and", "for", "weekly", "daily", "review", "update"}


class UserError(ValueError):
    pass


def resp(status: int, body) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"}, "body": json.dumps(body, default=str)}


def now_iso(clock=None) -> str:
    return (clock() if clock else datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Ctx:
    table: Any                      # DailyCalendar's own table: Undo records, briefing markers, inbox IDs
    settings: dict
    cal_fn: Any = None              # () -> Calendar, or raises UserError when Google is not connected
    model: Any = None
    docs_fn: Any = None             # () -> DailyDocuments' index (read only)
    notes_fn: Any = None            # () -> DailyNotes' notes (read only)
    emit: Any = None
    phone: Any = None               # (headline, text, url) -> None: DailyNotes' phone queue
    clock: Any = None

    def cal(self) -> Calendar:
        if not self.cal_fn:
            raise UserError("Google is not connected: click Connect Google in DailyDocuments")
        return self.cal_fn()

    def now(self) -> datetime:
        return (self.clock() if self.clock else datetime.now(UTC)).astimezone(TZ)


def on(s: dict, name: str) -> bool:
    return str(s.get(f"features/{name}/enabled", "true")) == "true"


# ---------- reading the calendar and linking documents and notes ----------
def window(ctx: Ctx, days_before: int, days_after: int) -> list[tuple[str, dict]]:
    g = ctx.cal()
    n = ctx.now()
    t1 = (n - timedelta(days=days_before)).replace(hour=0, minute=0, second=0, microsecond=0)
    t2 = (n + timedelta(days=days_after)).replace(hour=23, minute=59, second=0, microsecond=0)
    out = []
    for c in g.calendars():
        for e in g.events(c["id"], t1.isoformat(), t2.isoformat()):
            if e.get("status") != "cancelled":
                out.append((c["id"], e))
    return sorted(out, key=lambda ce: start_of(ce[1]))


def words(e: dict) -> tuple[list[str], list[str]]:
    """Title words and the guests' first names, without stop words, numbers or Fred's own names."""
    title = [w for w in re.findall(r"[a-z][a-z0-9]{3,}", (e.get("summary") or "").lower()) if w not in STOP and w not in OWNER]
    names = [re.split(r"[ ._-]", (a.get("displayName") or a.get("email", "").split("@")[0]).strip().lower())[0] for a in e.get("attendees", []) if not a.get("self")]
    return list(dict.fromkeys(title)), [n for n in dict.fromkeys(names) if len(n) > 2 and n not in OWNER]


def matches(items: list[dict], ws: tuple[list[str], list[str]], text, k: int) -> list[dict]:
    """Two title words, or one guest's name, must appear; one title word alone is enough only for a one-word title."""
    title, names = ws
    need = 1 if len(title) <= 1 else 2
    scored, seen = [], set()
    for it in items:
        h = text(it).lower()
        t = sum(1 for w in title if re.search(rf"\b{re.escape(w)}", h))
        n = sum(1 for w in names if re.search(rf"\b{re.escape(w)}\b", h))
        if t >= need or n:
            scored.append((t + 2 * n, it))
    out = []
    for _, it in sorted(scored, key=lambda x: -x[0]):
        key = (it.get("title") or "").strip().lower()
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out[:k]


def view(cal_id: str, e: dict, docs: list[dict], notes: list[dict]) -> dict:
    """An event for the page, with its documents (attachments first) and notes, matched on title words and people."""
    ws = words(e)
    att = [{"title": a.get("title", "file"), "url": a.get("fileUrl", ""), "id": a.get("fileId")} for a in e.get("attachments", [])]
    att_ids = {a["id"] for a in att}
    linked = [{"title": d["title"], "url": d.get("url", ""), "id": d["id"]} for d in matches(docs, ws, lambda d: d.get("title", ""), 3) if d["id"] not in att_ids]
    live = [n for n in notes if not n.get("deleted_at") and not n.get("archived")]
    nts = matches(live, ws, lambda n: f"{n.get('title', '')} {n.get('body', '')} {' '.join(n.get('labels') or [])}", 3)
    todos = [{"text": i["text"], "due": i.get("due"), "note_id": n["id"]} for n in nts for i in n.get("items") or [] if not i.get("done")][:5]
    s, t = start_of(e), end_of(e)
    me = next((a for a in e.get("attendees", []) if a.get("self")), {})
    return {"calendar_id": cal_id, "id": e["id"], "title": e.get("summary", "(no title)"), "start": s, "end": t, "all_day": len(s) == 10,
            "location": e.get("location", ""), "meet": e.get("hangoutLink", ""), "url": e.get("htmlLink", ""), "declined": me.get("responseStatus") == "declined",
            "people": [{"name": a.get("displayName") or a.get("email", ""), "email": a.get("email", ""), "status": a.get("responseStatus", "")}
                       for a in e.get("attendees", []) if not a.get("self")][:20],
            "documents": att + linked, "notes": [{"title": n.get("title") or "(untitled)", "id": n["id"]} for n in nts], "todos": todos,
            "from_note": (re.search(r"#note-(n[0-9a-f]{12})", e.get("description") or "") or [None, None])[1]}


# ---------- doing things, with Undo ----------
def when(d: date, t: str | None, mins: int) -> tuple[dict, dict]:
    if not t:
        return {"date": d.isoformat()}, {"date": (d + timedelta(days=1)).isoformat()}
    h, m = map(int, t.split(":"))
    a = datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)
    return ({"dateTime": a.isoformat(), "timeZone": "America/Chicago"}, {"dateTime": (a + timedelta(minutes=mins)).isoformat(), "timeZone": "America/Chicago"})


def others(e: dict) -> bool:
    return any(not a.get("self") for a in e.get("attendees", []))


def remember(ctx: Ctx, action: str, cal_id: str, event_id: str, title: str, before: dict | None) -> str:
    uid = secrets.token_hex(6)
    gone = (ctx.clock() if ctx.clock else datetime.now(UTC)) + timedelta(hours=24)
    ctx.table.put({"PK": "USER#fred", "SK": f"UNDO#{now_iso(ctx.clock)}#{uid}", "id": uid, "action": action, "calendar_id": cal_id, "event_id": event_id,
                   "title": title, "before": json.dumps(before) if before else None, "ttl": int(gone.timestamp()), "time": now_iso(ctx.clock)})
    return uid


def fmt(e_start: str) -> str:
    x = local(e_start)
    return f"{x:%a %b} {x.day}" + ("" if len(e_start) == 10 else f", {x:%I:%M %p}".replace(" 0", " "))


def create(ctx: Ctx, cal_id: str, title: str, d: date, t: str | None, mins: int, invite: list[str], extra: str = "", location: str = "") -> dict:
    start, end = when(d, t, mins)
    body = {"summary": title, "start": start, "end": end, "description": (extra + "\n" if extra else "") + "Added by DailyCalendar.",
            **({"location": location} if location else {}), **({"attendees": [{"email": x} for x in invite]} if invite else {})}
    return ctx.cal().insert(cal_id, body, notify=bool(invite))


def run(ctx: Ctx, p: dict, slots_cal: list[str]) -> dict:
    g = ctx.cal()
    a = p["action"]
    if a == "answer":
        return {"reply": p["answer"]}
    if a == "free":
        d1, d2 = p["from"], p["to"]
        t1 = datetime(d1.year, d1.month, d1.day, tzinfo=TZ)
        t2 = datetime(d2.year, d2.month, d2.day, 23, 59, tzinfo=TZ)
        slots = agent.free_slots(g.busy(slots_cal, t1.isoformat(), t2.isoformat()), d1, d2, p["minutes"], ctx.settings.get("hours/start", "08:00"),
                                 ctx.settings.get("hours/end", "18:00"), ctx.now())
        if not slots:
            return {"reply": f"No free {p['minutes']} minutes between {d1:%a %b} {d1.day} and {d2:%a %b} {d2.day} in working hours.", "slots": []}
        def t(x):
            return f"{x:%I:%M %p}".lstrip("0").replace(":00", "")
        return {"reply": f"Free for {p['minutes']} minutes: " + "; ".join(f"{a:%a} {t(a)}–{t(b)}" for a, b in slots) + ".",
                "slots": [[a.isoformat(), b.isoformat()] for a, b in slots]}
    if a == "create":
        extra = f"With: {', '.join(p['unknown'])} (no email known, not invited)" if p["unknown"] else ""
        e = create(ctx, "primary", p["title"], p["date"], p["time"], p["minutes"], p["invite"], extra, p["location"])
        uid = remember(ctx, "create", "primary", e["id"], p["title"], None)
        if ctx.emit:
            ctx.emit([event("calendar.event.created", {"event_id": e["id"], "title": p["title"], "start": start_of(e), "url": e.get("htmlLink", "")}, e["id"], ctx.clock)])
        who = f", invited {', '.join(p['invite'])}" if p["invite"] else ""
        miss = f" I didn't invite {', '.join(p['unknown'])}: no email known yet." if p["unknown"] else ""
        return {"reply": f"Added {p['title']}, {fmt(start_of(e))}{who}.{miss}", "undo": uid, "url": e.get("htmlLink", "")}
    ev = p["event"]
    cal_id = ev.get("_calendar", "primary")
    notify = others(ev)
    if a == "cancel":
        g.delete(cal_id, ev["id"], notify)
        keep = {k: ev[k] for k in ("summary", "description", "location", "start", "end", "attendees", "attachments") if k in ev}
        uid = remember(ctx, "cancel", cal_id, ev["id"], ev.get("summary", ""), keep)
        return {"reply": f"Cancelled {ev.get('summary', 'the event')} ({fmt(start_of(ev))})" + (", and told the others." if notify else "."), "undo": uid}
    before = {k: ev[k] for k in ("summary", "start", "end") if k in ev}
    if a == "rename":
        g.patch(cal_id, ev["id"], {"summary": p["title"]}, notify=False)
        uid = remember(ctx, "change", cal_id, ev["id"], p["title"], before)
        return {"reply": f"Renamed to {p['title']}.", "undo": uid}
    start, end = when(p["date"], p["time"], p["minutes"])
    e = g.patch(cal_id, ev["id"], {"start": start, "end": end}, notify)
    uid = remember(ctx, "change", cal_id, ev["id"], ev.get("summary", ""), before)
    return {"reply": f"Moved {ev.get('summary', 'the event')} to {fmt(start_of(e) or start.get('dateTime', ''))}" + (", and told the others." if notify else "."),
            "undo": uid, "url": e.get("htmlLink", "")}


def undo(ctx: Ctx, uid: str) -> dict:
    rec = next((r for r in ctx.table.query("USER#fred", "UNDO#") if r.get("id") == uid), None)
    if not rec:
        raise UserError("nothing to undo (Undo lasts 24 hours)")
    g = ctx.cal()
    before = json.loads(rec["before"]) if rec.get("before") else None
    if rec["action"] == "create":
        try:
            ev = g.get(rec["calendar_id"], rec["event_id"])
            g.delete(rec["calendar_id"], rec["event_id"], others(ev))
        except GoogleError:
            pass  # already gone
        msg = f"Removed {rec['title']}."
    elif rec["action"] == "cancel":
        g.insert(rec["calendar_id"], before, notify=others(before))
        msg = f"Put {rec['title']} back."
    else:
        ev = g.get(rec["calendar_id"], rec["event_id"])
        g.patch(rec["calendar_id"], rec["event_id"], before, notify=others(ev) and before.get("start") != ev.get("start"))
        msg = f"Changed {before.get('summary', rec['title'])} back."
    ctx.table.delete(rec["PK"], rec["SK"])
    return {"reply": msg}


def event(kind: str, data: dict, subject: str, clock=None) -> dict:
    return {"spec": "daily-event/1", "source": "dailycalendar", "type": kind, "id": f"evt-{secrets.token_hex(8)}", "time": now_iso(clock),
            "user": "fred", "origin": "suite", "subject": f"dailycalendar:event:{subject}", "data": data}


def route(method: str, path: str, query: dict, body: dict, ctx: Ctx) -> tuple[int, object]:  # noqa: C901
    s = ctx.settings
    if method == "GET" and path == "/status":
        return 200, {"connected": bool(ctx.cal_fn), "hours": [s.get("hours/start"), s.get("hours/end")]}
    if method == "GET" and path == "/events":
        days = min(max(int(query.get("days", "7") or 7), 1), 31)
        items = window(ctx, 0, days)
        docs = ctx.docs_fn() if ctx.docs_fn else []
        notes = ctx.notes_fn() if ctx.notes_fn else []
        out: dict[str, list] = {}
        for cal_id, e in items:
            out.setdefault(local(start_of(e)).date().isoformat(), []).append(view(cal_id, e, docs, notes))
        return 200, {"days": [{"date": d, "events": evs} for d, evs in sorted(out.items())], "today": ctx.now().date().isoformat()}
    if method == "POST" and path == "/command":
        if not on(s, "command"):
            return 403, {"error": "the assistant is turned off in settings"}
        items = window(ctx, 0, 21)
        evs = [{**e, "_calendar": c} for c, e in items]
        try:
            p = agent.plan(str(body.get("text", "")), evs, ctx.now(), ctx.model)
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        return 200, run(ctx, p, sorted({c for c, _ in items} | {"primary"}))
    if method == "POST" and path == "/undo":
        return 200, undo(ctx, str(body.get("id", "")))
    if method == "GET" and path == "/changes":
        recs = sorted(ctx.table.query("USER#fred", "UNDO#"), key=lambda r: r["SK"], reverse=True)[:10]
        return 200, [{k: r.get(k) for k in ("id", "action", "title", "time")} for r in recs]
    if method == "POST" and path == "/agenda":
        if not on(s, "agenda"):
            return 403, {"error": "agendas are turned off in settings"}
        e = ctx.cal().get(str(body.get("calendar_id", "primary")), str(body.get("event_id", "")))
        ctx.emit([event("calendar.agenda.requested", {"calendar_id": str(body.get("calendar_id", "primary")), "event_id": e["id"], "title": e.get("summary", ""),
                                                      "start": start_of(e), "people": [a.get("displayName") or a.get("email", "") for a in e.get("attendees", []) if not a.get("self")]},
                       e["id"], ctx.clock)])
        return 200, {"reply": "DailyDocuments is writing the agenda; it appears on the event in about a minute."}
    if method == "POST" and path == "/attach":
        doc = next((d for d in (ctx.docs_fn() if ctx.docs_fn else []) if d["id"] == body.get("file_id")), None)
        if not doc:
            raise UserError("no such document in DailyDocuments")
        cal_id, eid = str(body.get("calendar_id", "primary")), str(body.get("event_id", ""))
        e = ctx.cal().get(cal_id, eid)
        att = [a for a in e.get("attachments", []) if a.get("fileId") != doc["id"]] + [{"fileUrl": doc["url"], "title": doc["title"], "fileId": doc["id"]}]
        ctx.cal().patch(cal_id, eid, {"attachments": att[:25]}, notify=False)
        return 200, {"reply": f"Attached {doc['title']}."}
    if method == "GET" and path == "/documents":
        return 200, [{"id": d["id"], "title": d.get("title", ""), "kind": d.get("kind"), "url": d.get("url", "")}
                     for d in sorted(ctx.docs_fn() if ctx.docs_fn else [], key=lambda d: d.get("modified", ""), reverse=True)][:300]
    return 404, {"error": "not found"}


# ---------- Inbox: a meeting found in a note (IU-02) ----------
def handle_inbox(ev: dict, ctx: Ctx) -> str:
    detail = ev.get("detail") or {}
    eid = detail.get("id") or ev.get("id")
    if not eid or ev.get("detail-type") != "note.meeting.detected":
        return "ignored"
    if str(ctx.settings.get("IU-02/enabled", "true")) != "true":
        return "IU-02 is turned off in settings"
    if not ctx.table.put({"PK": f"INBOX#{eid}", "SK": "META", "ttl": int(time.time()) + 7 * 86400}, if_absent=True):
        return "duplicate"
    d = detail.get("data") or {}
    dr = d.get("draft") or {}
    try:
        day = date.fromisoformat(str(dr.get("date", ""))[:10])
    except ValueError:
        return "ignored: no date"
    if day < ctx.now().date():
        return "ignored: in the past"
    nid = str(d.get("note_id", ""))
    people = ", ".join(str(x) for x in dr.get("people") or [])
    extra = f"From DailyNotes: {SITE}/docs2/dailynotes/#note-{nid}" + (f"\nWith: {people} (not invited)" if people else "")
    e = create(ctx, "primary", str(dr.get("title") or d.get("title") or "Meeting")[:200], day, agent.hhmm(dr.get("time")), agent.minutes(dr.get("minutes")), [], extra)
    remember(ctx, "create", "primary", e["id"], e.get("summary", ""), None)
    if ctx.emit:
        ctx.emit([event("calendar.event.created", {"event_id": e["id"], "title": e.get("summary", ""), "start": start_of(e), "url": e.get("htmlLink", ""), "note_id": nid},
                        e["id"], ctx.clock)])
    return "created event"


# ---------- Briefer: 10 minutes before each event (IU-25) ----------
def brief(ctx: Ctx, lead_from: int = 9, lead_to: int = 16) -> list[str]:
    """Events starting 9 to 16 minutes from now (the Mac delivers within 5) get one briefing each on the iPhone."""
    n = ctx.now()
    g = ctx.cal()
    notes = ctx.notes_fn() if ctx.notes_fn else []
    docs = ctx.docs_fn() if ctx.docs_fn else []
    sent = []
    for c in g.calendars():
        for e in g.events(c["id"], (n + timedelta(minutes=lead_from)).isoformat(), (n + timedelta(minutes=lead_to)).isoformat()):
            s = start_of(e)
            if len(s) == 10 or e.get("status") == "cancelled" or local(s) < n + timedelta(minutes=lead_from - 1):
                continue
            v = view(c["id"], e, docs, notes)
            if v["declined"] or not ctx.table.put({"PK": f"BRIEF#{e['id']}#{s}", "SK": "META", "ttl": int(time.time()) + 2 * 86400}, if_absent=True):
                continue
            mins = max(1, round((local(s) - n).total_seconds() / 60))
            who = ", ".join(p["name"] for p in v["people"][:4])
            lines = [x for x in (f"With {who}" if who else "", v["location"] and f"Where: {v['location']}", v["documents"] and f"Agenda: {v['documents'][0]['url']}",
                                 v["todos"] and f"Open: {'; '.join(t['text'] for t in v['todos'][:3])}") if x]
            ctx.phone(f"In {mins} min: {v['title']} at {local(s):%I:%M %p}".replace(" 0", " "), "\n".join(lines)[:300], v["meet"] or v["url"])
            sent.append(e["id"])
    return sent


# ---------- Morning digest ----------
def digest(ctx: Ctx) -> dict:
    link = [{"title": "Open DailyCalendar", "url": f"{SITE}/docs2/dailycalendar/"}]
    try:
        items = [e for _, e in window(ctx, 0, 0) if not any(a.get("self") and a.get("responseStatus") == "declined" for a in e.get("attendees", []))]
    except (UserError, GoogleError) as exc:
        return {"standard": "dailytask/1", "status": "ok", "summary": str(exc)[:200], "widget": "text", "data": {"text": str(exc)}, "links": link}
    timed = [e for e in items if len(start_of(e)) > 10]
    overlaps = sum(1 for a, b in zip(timed, timed[1:]) if local(start_of(b)) < local(end_of(a)))
    first = f", first at {local(start_of(timed[0])):%I:%M %p}".replace(" 0", " ") + f" ({timed[0].get('summary', '')[:40]})" if timed else ""
    summary = f"{len(items)} event{'s' if len(items) != 1 else ''} today{first}" + (f", {overlaps} overlap{'s' if overlaps > 1 else ''}" if overlaps else "")
    rows = [[("all day" if len(start_of(e)) == 10 else f"{local(start_of(e)):%H:%M}"), e.get("summary", ""), len([a for a in e.get("attendees", []) if not a.get("self")])]
            for e in items]
    return {"standard": "dailytask/1", "status": "ok", "summary": summary[:200], "widget": "table",
            "data": {"columns": ["Time", "Event", "People"], "rows": rows}, "links": link}


# ---------- Lambda wiring ----------
def _ctx() -> Ctx:
    from dailycalendar import aws
    s = {**aws.settings(), **aws.settings(prefix="/daily/suite/integrations/")}
    g = aws.google_settings()
    cal_fn = (lambda: Calendar(g["google/client-id"], g["secret/google/client-secret"], g["secret/google/refresh-token"])) if g["secret/google/refresh-token"] else None
    notes_t, docs_t = aws.DynamoTable(os.environ["NOTES_TABLE"]), aws.DynamoTable(os.environ["DOCS_TABLE"])

    def phone(headline: str, text: str, url: str) -> None:
        if str(aws.settings(prefix="/daily/dailynotes/").get("phone/briefings", "true")) != "true":
            return
        ts = now_iso()
        notes_t.put({"PK": "REMIND#fred", "SK": f"Q#{ts}#{time.time_ns():020d}", "kind": "briefings", "headline": headline[:120], "title": headline[:120],
                     "text": text, "url": url or f"{SITE}/docs2/dailycalendar/", "note_id": "", "time": ts, "ttl": int(time.time()) + 2 * 86400})

    return Ctx(table=aws.DynamoTable(os.environ["TABLE_NAME"]), settings=s, cal_fn=cal_fn, model=aws.bedrock_model(s["agent/model"]),
               docs_fn=lambda: docs_t.query("USER#fred", "FILE#"), notes_fn=lambda: notes_t.query("USER#fred", "NOTE#"), emit=aws.put_events, phone=phone)


def api_handler(event_, context):
    headers = {k.lower(): v for k, v in (event_.get("headers") or {}).items()}
    if not hmac.compare_digest(headers.get("x-origin-secret", ""), os.environ["ORIGIN_SECRET"]):
        return resp(403, {"error": "forbidden"})
    method = event_.get("requestContext", {}).get("http", {}).get("method", "GET")
    raw = event_.get("rawPath", "")
    path = raw[len(API_PREFIX):] if raw.startswith(API_PREFIX) else raw
    body = event_.get("body") or ""
    if event_.get("isBase64Encoded") and body:
        body = base64.b64decode(body).decode()
    try:
        data = json.loads(body) if body else {}
        if not isinstance(data, dict):
            raise UserError("send a JSON object")
        return resp(*route(method, path, event_.get("queryStringParameters") or {}, data, _ctx()))
    except (UserError, ValueError) as exc:
        return resp(400, {"error": str(exc)[:300]})
    except GoogleError as exc:
        return resp(502, {"error": str(exc)[:300]})


def inbox_handler(event_, context):
    ctx = _ctx()
    if not ctx.cal_fn:
        return "Google not connected"
    return handle_inbox(event_, ctx)


def briefer_handler(event_, context):
    ctx = _ctx()
    if not ctx.cal_fn or not on(ctx.settings, "briefing"):
        return {"skipped": True}
    try:
        return {"briefed": brief(ctx)}
    except GoogleError as exc:
        return {"error": str(exc)[:200]}


def digest_handler(event_, context):
    if not (isinstance(event_, dict) and event_.get("standard") == "dailytask/1"):
        return {"error": "this Lambda answers dailytask/1 events only"}
    ctx = _ctx()
    if not ctx.cal_fn:
        return {"standard": "dailytask/1", "status": "ok", "summary": "Google not connected (Connect Google in DailyDocuments)", "widget": "text",
                "data": {"text": "Connect Google in DailyDocuments."}, "links": [{"title": "Open DailyCalendar", "url": f"{SITE}/docs2/dailycalendar/"}]}
    return digest(ctx)
