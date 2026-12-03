import os, tempfile, importlib
os.environ["SLOTRESCUE_DB"] = tempfile.mktemp(suffix=".db")
import app as appmod
from fastapi.testclient import TestClient
c = TestClient(appmod.app)

def setup_function(_): c.post("/api/reset")

def mk(n_wl=5):
    sid = c.post("/api/slots", json={"starts": "Fri 09:30", "provider": "Dr. Khan", "patient": "A"}).json()["id"]
    for i in range(n_wl):
        c.post("/api/waitlist", json={"name": f"P{i} Test", "phone": f"+1555000{i}"})
    return sid

def test_cancel_sends_wave_of_three():
    sid = mk()
    assert c.post(f"/api/slots/{sid}/cancel").json()["offers_sent"] == 3
    assert len(c.get("/api/state").json()["outbox"]) == 3

def test_first_confirm_wins_second_loses():
    sid = mk(); c.post(f"/api/slots/{sid}/cancel")
    t = [o["token"] for o in c.get("/api/state").json()["offers"]]
    assert c.post(f"/api/offer/{t[1]}/confirm").json()["confirmed"] is True
    assert c.post(f"/api/offer/{t[0]}/confirm").json()["confirmed"] is False
    s = c.get("/api/state").json()["slots"][0]
    assert s["status"] == "filled" and s["patient"] == "P1 Test"

def test_next_wave_skips_already_offered():
    sid = mk(5); c.post(f"/api/slots/{sid}/cancel")
    assert c.post(f"/api/slots/{sid}/next-wave").json()["offers_sent"] == 2
    assert c.post(f"/api/slots/{sid}/next-wave").json()["offers_sent"] == 0

def test_cannot_cancel_twice_and_unknown_404():
    sid = mk(); c.post(f"/api/slots/{sid}/cancel")
    assert c.post(f"/api/slots/{sid}/cancel").status_code == 409
    assert c.post("/api/slots/999/cancel").status_code == 404

def test_filled_patient_leaves_waitlist_and_offer_unavailable():
    sid = mk(); c.post(f"/api/slots/{sid}/cancel")
    t = [o["token"] for o in c.get("/api/state").json()["offers"]]
    c.post(f"/api/offer/{t[0]}/confirm")
    assert c.get(f"/api/offer/{t[1]}").json()["available"] is False
    assert [w for w in c.get("/api/state").json()["waitlist"] if w["id"]][0]["active"] == 0

def test_validation_and_bad_token():
    assert c.post("/api/waitlist", json={"name": " ", "phone": "1"}).status_code == 422
    assert c.get("/api/offer/nope").status_code == 404
    assert c.post("/api/offer/nope/confirm").status_code == 404
