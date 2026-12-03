# SlotRescue

A small web app that refills cancelled clinic appointments from a waitlist. When a slot is cancelled, the next 3 waitlisted patients get a claim link. The first to confirm wins; everyone else is told the slot is gone and stays on the list. A "next wave" button offers the slot to the following patients.

Built with FastAPI + SQLite + plain HTML/JS. SMS sending is **simulated** (an outbox table), so no real messages go out. Demo data is sample data.

```
pip install fastapi uvicorn httpx pytest
uvicorn app:app --port 8000
pytest
```

Files: app.py (API), index.html (clinic dashboard), offer.html (patient view), test_app.py.

Tests cover: wave of 3 offers, first-confirm-wins race, wave skipping, double cancel, validation.
