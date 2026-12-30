import { useCallback, useEffect, useRef, useState } from 'react'

// DailyCalendar version 1a (Docs/007): today and the week from Google Calendar, an assistant that does what Fred types at once (with Undo),
// each event's documents and notes, Make agenda, Attach document. Google Calendar stays the record and the place to edit by hand.
const API = '/docs2/dailycalendar/api'

async function call(method, path, body) {
  let r
  try {
    r = await fetch(API + path, { method, credentials: 'same-origin', headers: body ? { 'content-type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined })
  } catch { throw new Error('signin') }
  if (r.redirected || r.status === 401) throw new Error('signin')
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(data.error || `error ${r.status}`)
  return data
}

const hm = (iso) => new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Chicago' })
function dayTitle(d, today) {
  const x = new Date(`${d}T12:00:00`)
  const label = x.toLocaleDateString('en-US', { weekday: 'long', month: 'short', day: 'numeric' })
  const diff = Math.round((x - new Date(`${today}T12:00:00`)) / 864e5)
  return diff === 0 ? `Today · ${label}` : diff === 1 ? `Tomorrow · ${label}` : label
}

function useVoice(onText) {
  const [on, setOn] = useState(false)
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition
  const start = () => {
    if (!Rec) { alert('This browser has no speech recognition. Use Chrome or Safari.'); return }
    const r = new Rec(); r.lang = 'en-US'
    r.onresult = (e) => onText(e.results[0][0].transcript); r.onend = () => setOn(false); r.onerror = () => setOn(false)
    setOn(true); r.start()
  }
  return { on, start }
}

function Ask({ onDone, setError }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [out, setOut] = useState(null)
  const go = useCallback(async (t) => {
    if (!t.trim()) return
    setBusy(true); setOut(null)
    try { const r = await call('POST', '/command', { text: t }); setOut(r); setText(''); onDone() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }, [onDone, setError])
  const voice = useVoice((t) => { setText(t); go(t) })
  async function undo() { try { const r = await call('POST', '/undo', { id: out.undo }); setOut({ reply: r.reply }); onDone() } catch (e) { setError(e.message) } }
  return (
    <section className="panel">
      <h2>Tell your calendar</h2>
      <div className="row">
        <input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && go(text)}
          placeholder="Book 30 minutes with Alex Tuesday at 10 · Move the dentist to Friday at 3 · When am I free Thursday for an hour?" aria-label="Calendar request" />
        <button className="mic" onClick={voice.start} aria-label="Speak">{voice.on ? '■' : '🎙'}</button>
        <button onClick={() => go(text)} disabled={busy}>{busy ? 'Doing…' : 'Do it'}</button>
      </div>
      {out && <p className="reply">{out.reply} {out.url && <a href={out.url} target="_blank" rel="noreferrer">Open in Google</a>}
        {out.undo && <button className="ghost small-btn" onClick={undo}>Undo</button>}</p>}
      <p className="muted small">Done at once in Google Calendar. People are invited only if their email is already on your events or you type it. Undo works for 24 hours.</p>
    </section>
  )
}

function Changes({ items, onUndo }) {
  if (!items.length) return null
  return (
    <section className="panel changes">
      <h2>Recent changes</h2>
      <ul>{items.map((c) => <li key={c.id}><span>{{ create: 'Added', cancel: 'Cancelled', change: 'Changed' }[c.action]} <b>{c.title}</b></span>
        <span className="muted">{new Date(c.time).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}</span>
        <button className="link" onClick={() => onUndo(c.id)}>Undo</button></li>)}</ul>
    </section>
  )
}

function Event({ e, docs, act }) {
  const [picking, setPicking] = useState(false)
  const now = Date.now()
  const past = !e.all_day && new Date(e.end) < now
  return (
    <li className={`event ${past ? 'past' : ''} ${e.declined ? 'declined' : ''}`}>
      <div className="when">{e.all_day ? 'All day' : <>{hm(e.start)}<br /><span className="muted">{hm(e.end)}</span></>}</div>
      <div className="what">
        <a className="title" href={e.url} target="_blank" rel="noreferrer">{e.title}</a>
        <div className="meta">
          {e.people.length > 0 && <span>👥 {e.people.slice(0, 5).map((p) => p.name).join(', ')}{e.people.length > 5 ? ` +${e.people.length - 5}` : ''}</span>}
          {e.location && <span>📍 {e.location}</span>}
          {e.meet && <a href={e.meet} target="_blank" rel="noreferrer">🎥 Join</a>}
          {e.from_note && <a href={`/docs2/dailynotes/#note-${e.from_note}`}>📝 from a note</a>}
        </div>
        {(e.documents.length > 0 || e.notes.length > 0) && <div className="links">
          {e.documents.map((d) => <a key={d.id || d.url} className="chip doc" href={d.url} target="_blank" rel="noreferrer">📄 {d.title}</a>)}
          {e.notes.map((n) => <a key={n.id} className="chip note" href={`/docs2/dailynotes/#note-${n.id}`}>📝 {n.title}</a>)}
        </div>}
        {e.todos.length > 0 && <ul className="todos">{e.todos.map((t, i) => <li key={i}>☐ {t.text}{t.due ? <span className="muted"> · {t.due}</span> : ''}</li>)}</ul>}
        {!(e.all_day && e.people.length === 0) && <div className="actions">
          <button className="link" onClick={() => act('agenda', e)}>Make agenda</button>
          <button className="link" onClick={() => setPicking(!picking)}>Attach document</button>
          {picking && <select autoFocus defaultValue="" onChange={(x) => { setPicking(false); if (x.target.value) act('attach', e, x.target.value) }} aria-label="Document">
            <option value="">Pick a document…</option>{docs.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}</select>}
        </div>}
      </div>
    </li>
  )
}

export default function App() {
  const [data, setData] = useState(null)
  const [days, setDays] = useState(7)
  const [docs, setDocs] = useState([])
  const [changes, setChanges] = useState([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const timer = useRef(null)

  const load = useCallback(async () => {
    try {
      const [d, c] = await Promise.all([call('GET', `/events?days=${days}`), call('GET', '/changes')])
      setData(d); setChanges(c); setError('')
    } catch (e) { setError(e.message) }
  }, [days])
  useEffect(() => { load() }, [load])
  useEffect(() => { call('GET', '/documents').then(setDocs).catch(() => {}) }, [])

  async function act(what, e, fileId) {
    try {
      const r = await call('POST', what === 'agenda' ? '/agenda' : '/attach', { calendar_id: e.calendar_id, event_id: e.id, file_id: fileId })
      setNotice(r.reply)
      clearTimeout(timer.current); timer.current = setTimeout(load, what === 'agenda' ? 60000 : 1500)
    } catch (x) { setError(x.message) }
  }
  async function undo(id) { try { setNotice((await call('POST', '/undo', { id })).reply); load() } catch (e) { setError(e.message) } }

  return (
    <>
      <nav className="topnav"><a href="/">← FFJ Consulting</a><span className="title">DailyCalendar</span>
        <span><a href="/docs2/dailynotes/">DailyNotes</a> · <a href="/docs2/dailydocuments/">DailyDocuments</a> · <a href="/docs2/dailytasks/">Daily Tasks</a></span></nav>
      <main className="wrap">
        {error === 'signin' ? <div className="error">Your sign-in has expired. <a href="/docs2/dailycalendar/">Sign in again</a>.</div>
          : error && <div className="error">{error} {/Connect Google/.test(error) && <a className="btn-inline" href="/docs2/dailydocuments/api/google/start">Connect Google (add Calendar)</a>} <button className="link" onClick={() => setError('')}>dismiss</button></div>}
        {notice && <div className="notice">{notice} <button className="link" onClick={() => setNotice('')}>dismiss</button></div>}
        <Ask onDone={load} setError={setError} />
        <Changes items={changes} onUndo={undo} />
        <section className="panel">
          <div className="bar"><h2>Schedule</h2>
            {[[1, 'Today'], [7, 'Week'], [14, '2 weeks']].map(([n, l]) => <button key={n} className={days === n ? '' : 'ghost'} onClick={() => setDays(n)}>{l}</button>)}
            <button className="ghost" onClick={load}>Refresh</button>
          </div>
          {!data ? <p className="muted">{error ? '' : 'Loading…'}</p> : data.days.length === 0 ? <p className="muted">Nothing on your calendar.</p>
            : (data.days[0]?.date === data.today ? data.days : [{ date: data.today, events: [] }, ...data.days]).map((d) => (
              <div key={d.date} className="day">
                <h3>{dayTitle(d.date, data.today)}</h3>
                {d.events.length === 0 ? <p className="muted">Nothing on your calendar.</p>
                  : <ul className="events">{d.events.map((e) => <Event key={`${e.calendar_id}/${e.id}`} e={e} docs={docs} act={act} />)}</ul>}
              </div>))}
        </section>
        <footer>DailyCalendar · part of the Daily suite · your events stay in Google Calendar · a briefing reaches your iPhone 10 minutes before each meeting</footer>
      </main>
    </>
  )
}
