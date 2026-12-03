"""SlotRescue - refill cancelled clinic appointments from a waitlist, first-confirm-wins."""
import secrets, sqlite3, os, time
from datetime import datetime
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

DB = os.environ.get("SLOTRESCUE_DB", "slotrescue.db")
WAVE = 3  # patients offered per wave
app = FastAPI(title="SlotRescue")

def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS slots(id INTEGER PRIMARY KEY, starts TEXT, provider TEXT,
        patient TEXT, status TEXT, cancelled_at REAL, filled_at REAL);
    CREATE TABLE IF NOT EXISTS waitlist(id INTEGER PRIMARY KEY, name TEXT, phone TEXT,
        added REAL, active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS offers(token TEXT PRIMARY KEY, slot_id INTEGER, wl_id INTEGER,
        status TEXT, sent_at REAL);
    CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, to_name TEXT, phone TEXT,
        body TEXT, sent_at REAL);
    """)
    c.commit(); c.close()
init()

class Slot(BaseModel):
    starts: str
    provider: str
    patient: str

class Wl(BaseModel):
    name: str
    phone: str

def fmt(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts else None

@app.post("/api/slots")
def add_slot(s: Slot):
    c = db()
    cur = c.execute("INSERT INTO slots(starts,provider,patient,status) VALUES(?,?,?,'booked')",
                    (s.starts, s.provider, s.patient))
    c.commit(); i = cur.lastrowid; c.close()
    return {"id": i}

@app.post("/api/waitlist")
def add_wl(w: Wl):
    if not w.name.strip() or not w.phone.strip():
        raise HTTPException(422, "name and phone required")
    c = db()
    cur = c.execute("INSERT INTO waitlist(name,phone,added) VALUES(?,?,?)",
                    (w.name.strip(), w.phone.strip(), time.time()))
    c.commit(); i = cur.lastrowid; c.close()
    return {"id": i}

def send_wave(c, slot):
    """Offer the slot to the next WAVE waitlisted patients who were not offered it yet."""
    asked = {r["wl_id"] for r in c.execute("SELECT wl_id FROM offers WHERE slot_id=?", (slot["id"],))}
    sent = 0
    for p in c.execute("SELECT * FROM waitlist WHERE active=1 ORDER BY added"):
        if p["id"] in asked: continue
        if sent >= WAVE: break
        tok = secrets.token_urlsafe(8)
        now = time.time()
        c.execute("INSERT INTO offers VALUES(?,?,?,'sent',?)", (tok, slot["id"], p["id"], now))
        body = (f"Hi {p['name'].split()[0]}, an appointment with {slot['provider']} opened up "
                f"at {slot['starts']}. Reply-link to claim (first to confirm gets it): /offer/{tok}")
        c.execute("INSERT INTO outbox(to_name,phone,body,sent_at) VALUES(?,?,?,?)",
                  (p["name"], p["phone"], body, now))
        sent += 1
    return sent

@app.post("/api/slots/{sid}/cancel")
def cancel(sid: int):
    c = db()
    s = c.execute("SELECT * FROM slots WHERE id=?", (sid,)).fetchone()
    if not s: raise HTTPException(404, "slot not found")
    if s["status"] != "booked": raise HTTPException(409, f"slot is {s['status']}")
    c.execute("UPDATE slots SET status='open', cancelled_at=? WHERE id=?", (time.time(), sid))
    s = c.execute("SELECT * FROM slots WHERE id=?", (sid,)).fetchone()
    n = send_wave(c, s)
    c.commit(); c.close()
    return {"offers_sent": n}

@app.post("/api/slots/{sid}/next-wave")
def next_wave(sid: int):
    c = db()
    s = c.execute("SELECT * FROM slots WHERE id=?", (sid,)).fetchone()
    if not s or s["status"] != "open": raise HTTPException(409, "slot not open")
    n = send_wave(c, s); c.commit(); c.close()
    return {"offers_sent": n}

@app.get("/api/offer/{token}")
def get_offer(token: str):
    c = db()
    o = c.execute("SELECT o.*, s.starts, s.provider, s.status AS slot_status, w.name "
                  "FROM offers o JOIN slots s ON s.id=o.slot_id JOIN waitlist w ON w.id=o.wl_id "
                  "WHERE token=?", (token,)).fetchone()
    c.close()
    if not o: raise HTTPException(404, "offer not found")
    return {"name": o["name"], "starts": o["starts"], "provider": o["provider"],
            "available": o["slot_status"] == "open"}

@app.post("/api/offer/{token}/confirm")
def confirm(token: str):
    c = db()
    c.execute("BEGIN IMMEDIATE")  # serialise racing confirmations
    o = c.execute("SELECT * FROM offers WHERE token=?", (token,)).fetchone()
    if not o:
        c.rollback(); raise HTTPException(404, "offer not found")
    won = c.execute("UPDATE slots SET status='filled', patient=(SELECT name FROM waitlist WHERE id=?), "
                    "filled_at=? WHERE id=? AND status='open'",
                    (o["wl_id"], time.time(), o["slot_id"])).rowcount
    if won:
        c.execute("UPDATE offers SET status='accepted' WHERE token=?", (token,))
        c.execute("UPDATE offers SET status='expired' WHERE slot_id=? AND token!=? AND status='sent'",
                  (o["slot_id"], token))
        c.execute("UPDATE waitlist SET active=0 WHERE id=?", (o["wl_id"],))
    c.commit(); c.close()
    return {"confirmed": bool(won)}

@app.get("/api/state")
def state():
    c = db()
    slots = [dict(r, cancelled_at=fmt(r["cancelled_at"]), filled_at=fmt(r["filled_at"]),
                  fill_seconds=(round(r["filled_at"] - r["cancelled_at"], 1)
                                if r["filled_at"] and r["cancelled_at"] else None))
             for r in c.execute("SELECT * FROM slots ORDER BY id")]
    wl = [dict(r) for r in c.execute("SELECT id,name,phone,active FROM waitlist ORDER BY added")]
    out = [dict(r, sent_at=fmt(r["sent_at"])) for r in
           c.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT 8")]
    offers = [dict(r) for r in c.execute("SELECT token,slot_id,wl_id,status FROM offers")]
    filled = sum(1 for s in slots if s["status"] == "filled")
    cancelled = sum(1 for s in slots if s["cancelled_at"])
    c.close()
    return {"slots": slots, "waitlist": wl, "outbox": out, "offers": offers,
            "filled": filled, "cancelled": cancelled}

@app.post("/api/reset")
def reset():
    c = db()
    for t in ("slots", "waitlist", "offers", "outbox"): c.execute(f"DELETE FROM {t}")
    c.commit(); c.close(); return {"ok": True}

@app.get("/")
def index(): return FileResponse("index.html")

@app.get("/offer/{token}")
def offer_page(token: str): return FileResponse("offer.html")
