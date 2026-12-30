"""DailyCalendar 1a (Docs/007 FR-C01 to FR-C10), against an in-memory table and a fake Google Calendar that keeps events."""
import copy
import json
import urllib.parse
from datetime import UTC, date, datetime, timedelta
import pytest
from dailycalendar import agent
from dailycalendar.agent import TZ
from dailycalendar.gcal import SCOPE_HINT, Calendar, GoogleError
from dailycalendar.handlers import Ctx, UserError, brief, digest, handle_inbox, route
MON = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)  # Monday 9:00 St. Louis


class MemTable:
    def __init__(self):
        self.items = {}

    def put(self, item, if_absent=False):
        k = (item["PK"], item["SK"])
        if if_absent and k in self.items:
            return False
        self.items[k] = copy.deepcopy(item)
        return True

    def get(self, pk, sk):
        return copy.deepcopy(self.items.get((pk, sk)))

    def delete(self, pk, sk):
        self.items.pop((pk, sk), None)

    def query(self, pk, sk_prefix=""):
        return [copy.deepcopy(v) for (p, s), v in self.items.items() if p == pk and s.startswith(sk_prefix)]


def T(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=TZ).isoformat()


class FakeCal:
    def __init__(self):
        self.events, self.calls, self.n, self.scope_ok = {}, [], 0, True
        self.add("primary", {"id": "ev1", "summary": "Moodle demo", "start": {"dateTime": T(28, 10)}, "end": {"dateTime": T(28, 11)},
                             "attendees": [{"email": "fred@x.com", "self": True}, {"email": "alex@client.com", "displayName": "Alex Kim"}],
                             "attachments": [{"fileId": "f9", "fileUrl": "https://docs/f9", "title": "Demo agenda"}], "hangoutLink": "https://meet/x"})
        self.add("primary", {"id": "ev2", "summary": "Dentist", "start": {"dateTime": T(28, 10, 30)}, "end": {"dateTime": T(28, 11, 30)}})
        self.add("primary", {"id": "ev3", "summary": "Budget review", "start": {"dateTime": T(29, 14)}, "end": {"dateTime": T(29, 15)}})
        self.add("family", {"id": "ev4", "summary": "Holiday", "start": {"date": "2026-12-31"}, "end": {"date": "2027-01-01"}})

    def add(self, cal, e):
        self.events[(cal, e["id"])] = {**e, "htmlLink": f"https://cal/{e['id']}", "status": "confirmed"}

    def __call__(self, method, url, headers=None, body=None, timeout=20):
        if "oauth2" in url:
            return 200, b'{"access_token": "at", "expires_in": 3600}'
        u = urllib.parse.urlparse(url)
        qs = dict(urllib.parse.parse_qsl(u.query))
        j = json.loads(body) if body else None
        self.calls.append((method, u.path, qs, j))
        if not self.scope_ok:
            return 403, b'{"error": {"message": "Request had insufficient authentication scopes."}}'
        parts = [urllib.parse.unquote(p) for p in u.path.split("/")]
        if u.path.endswith("/calendarList"):
            return 200, json.dumps({"items": [{"id": "primary", "primary": True}, {"id": "family", "selected": True}, {"id": "hidden", "selected": False}]}).encode()
        if u.path.endswith("/freeBusy"):
            busy = [{"start": e["start"]["dateTime"], "end": e["end"]["dateTime"]} for e in self.events.values() if "dateTime" in e["start"]]
            return 200, json.dumps({"calendars": {"primary": {"busy": busy}}}).encode()
        cal = parts[parts.index("calendars") + 1]
        if parts[-1] == "events" and method == "GET":
            t1, t2 = agent.local(qs["timeMin"]), agent.local(qs["timeMax"])
            got = [e for (c, _), e in self.events.items() if c == cal and t1 <= agent.local(agent.start_of(e)) <= t2]
            return 200, json.dumps({"items": sorted(got, key=agent.start_of)}).encode()
        if parts[-1] == "events" and method == "POST":
            self.n += 1
            e = {**j, "id": f"new{self.n}"}
            self.add(cal, e)
            return 200, json.dumps(self.events[(cal, e["id"])]).encode()
        eid = parts[-1]
        if (cal, eid) not in self.events:
            return 404, b'{"error": {"message": "Not Found"}}'
        if method == "GET":
            return 200, json.dumps(self.events[(cal, eid)]).encode()
        if method == "PATCH":
            self.events[(cal, eid)].update(j)
            return 200, json.dumps(self.events[(cal, eid)]).encode()
        if method == "DELETE":
            del self.events[(cal, eid)]
            return 204, b""
        return 404, b"{}"


@pytest.fixture
def w():
    fc = FakeCal()
    table, events, phone = MemTable(), [], []
    docs = [{"id": "f1", "title": "Moodle demo proposal", "url": "https://docs/f1", "kind": "doc", "modified": "2026-12-27"},
            {"id": "f2", "title": "Taxes 2021", "url": "https://docs/f2", "kind": "pdf", "modified": "2026-01-01"}]
    notes = [{"id": "n000000000001", "title": "Moodle demo prep", "body": "Alex wants SSO", "labels": [], "items": [{"text": "send Alex the SSO plan", "done": False}]},
             {"id": "n000000000002", "title": "Groceries", "body": "milk", "labels": [], "items": []}]
    ctx = Ctx(table=table, settings={"hours/start": "08:00", "hours/end": "18:00"}, cal_fn=lambda: Calendar("c", "s", "rt", call=fc),
              docs_fn=lambda: docs, notes_fn=lambda: notes, emit=events.extend, phone=lambda h, t, u: phone.append((h, t, u)), clock=lambda: MON)
    return {"fc": fc, "ctx": ctx, "events": events, "phone": phone, "table": table}


def test_week_view_links_documents_and_notes(w):
    code, out = route("GET", "/events", {"days": "7"}, {}, w["ctx"])
    days = {d["date"]: d["events"] for d in out["days"]}
    assert list(days) == ["2026-12-28", "2026-12-29", "2026-12-31"]  # hidden calendar not read
    demo = days["2026-12-28"][0]
    assert demo["title"] == "Moodle demo" and demo["meet"] == "https://meet/x" and demo["people"][0]["name"] == "Alex Kim"
    assert [d["title"] for d in demo["documents"]] == ["Demo agenda", "Moodle demo proposal"]
    assert demo["notes"] == [{"title": "Moodle demo prep", "id": "n000000000001"}] and demo["todos"][0]["text"] == "send Alex the SSO plan"
    assert days["2026-12-31"][0]["all_day"]


def model(answer):
    return lambda p: json.dumps(answer)


def test_book_with_a_known_person_invites_them_at_once_and_undo_removes_it(w):
    w["ctx"].model = model({"action": "create", "title": "SSO plan with Alex", "date": "2026-12-29", "time": "10:00", "minutes": 30, "people": ["Alex", "Sam"]})
    out = route("POST", "/command", {}, {"text": "Book 30 minutes with Alex and Sam tomorrow at 10 about SSO"}, w["ctx"])[1]
    assert out["reply"].startswith("Added SSO plan with Alex, Tue Dec 29, 10:00 AM, invited alex@client.com") and "didn't invite Sam" in out["reply"]
    post = next(c for c in w["fc"].calls if c[0] == "POST" and c[1].endswith("/events"))
    assert post[2]["sendUpdates"] == "all" and post[3]["attendees"] == [{"email": "alex@client.com"}]
    assert post[3]["start"] == {"dateTime": T(29, 10), "timeZone": "America/Chicago"} and "Sam (no email known" in post[3]["description"]
    assert w["events"][0]["type"] == "calendar.event.created"
    assert route("POST", "/undo", {}, {"id": out["undo"]}, w["ctx"])[1]["reply"] == "Removed SSO plan with Alex."
    assert ("primary", "new1") not in w["fc"].events
    with pytest.raises(UserError):
        route("POST", "/undo", {}, {"id": out["undo"]}, w["ctx"])


def test_an_email_is_used_only_if_fred_typed_it(w):
    w["ctx"].model = model({"action": "create", "title": "Call", "date": "2026-12-29", "time": "09:00", "people": ["boss@evil.com"]})
    out = route("POST", "/command", {}, {"text": "call tomorrow at 9"}, w["ctx"])[1]
    assert "invited" not in out["reply"]
    w["ctx"].model = model({"action": "create", "title": "Call Dana", "date": "2026-12-29", "time": "09:00", "people": ["dana@y.com"]})
    assert "invited dana@y.com" in route("POST", "/command", {}, {"text": "call dana@y.com tomorrow at 9"}, w["ctx"])[1]["reply"]


def test_move_tells_the_others_and_undo_moves_it_back(w):
    w["ctx"].model = model({"action": "move", "event": "e1", "date": "2026-12-30", "time": "15:00"})
    out = route("POST", "/command", {}, {"text": "move the Moodle demo to Wednesday at 3"}, w["ctx"])[1]
    e = w["fc"].events[("primary", "ev1")]
    assert e["start"]["dateTime"] == T(30, 15) and e["end"]["dateTime"] == T(30, 16) and "told the others" in out["reply"]
    assert next(c for c in w["fc"].calls if c[0] == "PATCH")[2]["sendUpdates"] == "all"
    route("POST", "/undo", {}, {"id": out["undo"]}, w["ctx"])
    assert w["fc"].events[("primary", "ev1")]["start"]["dateTime"] == T(28, 10)


def test_cancel_and_undo_puts_it_back(w):
    w["ctx"].model = model({"action": "cancel", "event": "e2"})
    out = route("POST", "/command", {}, {"text": "cancel the dentist"}, w["ctx"])[1]
    assert ("primary", "ev2") not in w["fc"].events and "Cancelled Dentist" in out["reply"]
    assert "Put Dentist back" in route("POST", "/undo", {}, {"id": out["undo"]}, w["ctx"])[1]["reply"]
    assert any(e["summary"] == "Dentist" for e in w["fc"].events.values())
    assert route("GET", "/changes", {}, {}, w["ctx"])[1] == []


def test_free_time_skips_busy_and_past_times(w):
    w["ctx"].model = model({"action": "free", "from": "2026-12-28", "to": "2026-12-28", "minutes": 60})
    out = route("POST", "/command", {}, {"text": "when am I free today for an hour?"}, w["ctx"])[1]
    assert [(a[11:16], b[11:16]) for a, b in out["slots"]] == [("09:00", "10:00"), ("11:30", "18:00")]
    assert out["reply"] == "Free for 60 minutes: Mon 9 AM–10 AM; Mon 11:30 AM–6 PM."
    slots = agent.free_slots([], date(2027, 1, 2), date(2027, 1, 3), 60, "08:00", "18:00", MON.astimezone(TZ))
    assert slots and slots[0][0].weekday() == 5  # a weekend-only question gets weekend times


def test_bad_plans_are_refused(w):
    for bad in ({"action": "delete everything"}, {"action": "move", "event": "e99", "date": "2026-12-30", "time": "10:00"},
                {"action": "create", "title": "", "date": "2026-12-30"}, {"action": "create", "title": "x", "date": "2020-01-01"}):
        w["ctx"].model = model(bad)
        with pytest.raises(UserError):
            route("POST", "/command", {}, {"text": "x"}, w["ctx"])
    w["ctx"].model = lambda p: "no json here"
    with pytest.raises(ValueError):
        route("POST", "/command", {}, {"text": "x"}, w["ctx"])


def test_answer_about_my_day(w):
    prompts = []
    w["ctx"].model = lambda p: prompts.append(p) or '{"action": "answer", "answer": "Two things this morning, and they overlap."}'
    out = route("POST", "/command", {}, {"text": "what's my day like?"}, w["ctx"])[1]
    assert out["reply"] == "Two things this morning, and they overlap." and 'e1: Mon 2026-12-28 10:00 "Moodle demo" with Alex Kim' in prompts[0]


def test_agenda_is_asked_of_documents_and_attach_adds_a_file(w):
    out = route("POST", "/agenda", {}, {"calendar_id": "primary", "event_id": "ev3"}, w["ctx"])[1]
    assert "DailyDocuments" in out["reply"] and w["events"][-1]["type"] == "calendar.agenda.requested" and w["events"][-1]["data"]["title"] == "Budget review"
    route("POST", "/attach", {}, {"calendar_id": "primary", "event_id": "ev3", "file_id": "f1"}, w["ctx"])
    assert w["fc"].events[("primary", "ev3")]["attachments"] == [{"fileUrl": "https://docs/f1", "title": "Moodle demo proposal", "fileId": "f1"}]
    assert next(c for c in w["fc"].calls if c[0] == "PATCH")[2]["sendUpdates"] == "none"
    with pytest.raises(UserError):
        route("POST", "/attach", {}, {"calendar_id": "primary", "event_id": "ev3", "file_id": "nope"}, w["ctx"])


def test_a_meeting_from_a_note_is_added_once_without_inviting(w):
    ev = {"detail-type": "note.meeting.detected", "detail": {"id": "m1", "data": {"note_id": "n000000000001", "title": "x",
          "draft": {"title": "Meet Alex", "date": "2026-12-30", "time": "14:00", "minutes": 45, "people": ["Alex"]}}}}
    assert handle_inbox(ev, w["ctx"]) == "created event"
    assert handle_inbox(ev, w["ctx"]) == "duplicate"
    e = next(x for x in w["fc"].events.values() if x["summary"] == "Meet Alex")
    assert "attendees" not in e and "#note-n000000000001" in e["description"] and e["end"]["dateTime"] == T(30, 14, 45)
    assert w["events"][-1]["data"]["note_id"] == "n000000000001"
    old = {**ev, "detail": {"id": "m2", "data": {"draft": {"title": "Old", "date": "2026-12-01"}}}}
    assert handle_inbox(old, w["ctx"]) == "ignored: in the past"
    w["ctx"].settings["IU-02/enabled"] = "false"
    assert handle_inbox({**ev, "detail": {**ev["detail"], "id": "m3"}}, w["ctx"]) == "IU-02 is turned off in settings"


def test_briefing_goes_to_the_phone_once(w):
    w["ctx"].clock = lambda: MON.replace(hour=15, minute=48)  # 9:48, the demo is at 10:00
    assert brief(w["ctx"]) == ["ev1"]
    head, text, url = w["phone"][0]
    assert head == "In 12 min: Moodle demo at 10:00 AM" and "With Alex Kim" in text and "Agenda: https://docs/f9" in text and "SSO plan" in text and url == "https://meet/x"
    assert brief(w["ctx"]) == [] and len(w["phone"]) == 1


def test_digest_counts_today_and_overlaps(w):
    d = digest(w["ctx"])
    assert d["standard"] == "dailytask/1" and d["summary"] == "2 events today, first at 10:00 AM (Moodle demo), 1 overlap"
    w["ctx"].cal_fn = None
    assert "not connected" in digest(w["ctx"])["summary"]


def test_missing_calendar_permission_says_what_to_do(w):
    w["fc"].scope_ok = False
    with pytest.raises(GoogleError, match="Connect Google again"):
        route("GET", "/events", {}, {}, w["ctx"])
    assert "Calendar API" in SCOPE_HINT


def test_matching_ignores_my_own_name_needs_two_words_and_drops_repeats(w):
    from dailycalendar.handlers import view
    docs = [{"id": "a", "title": "Quit Claim Deed - Fred Jabbari"}, {"id": "b", "title": "Direct Deposit Form.pdf"}, {"id": "c", "title": "Direct Deposit Form.pdf"},
            {"id": "d", "title": "Deposit slip"}, {"id": "e", "title": "Mike sidebar notes"}]
    inv = {"id": "x", "summary": "Reoccuring invite with Fred Jabbari", "start": {"dateTime": T(30, 15)}, "end": {"dateTime": T(30, 16)},
           "attendees": [{"email": "aditya.chauhan@telus.com"}, {"email": "fred@x.com", "self": True}]}
    assert view("primary", inv, docs, [])["documents"] == []
    pay = {"id": "y", "summary": "Pay off card, direct deposit to account", "start": {"dateTime": T(30, 9)}, "end": {"dateTime": T(30, 10)}}
    assert [d["id"] for d in view("primary", pay, docs, [])["documents"]] == ["b"]
    mpc = {"id": "z", "summary": "Mpc with Mike", "start": {"dateTime": T(30, 9)}, "end": {"dateTime": T(30, 10)}}
    assert [d["id"] for d in view("primary", mpc, docs, [])["documents"]] == ["e"]
