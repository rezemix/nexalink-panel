from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel
from database import get_db
from routers.admin import require_admin
from services.telegram_channel import announce_update
from services.email import send_announcement_to_all

router = APIRouter()

class AnnouncementIn(BaseModel):
    title: str
    body: str
    type: str = "info"   # info | warning | success | promo
    active: int = 1
    notify_email: bool = False   # разослать всем по почте — включать не для каждого объявления

# ── Публичный: активное объявление для кабинета ───────────────────────────────
@router.get("/active")
def get_active():
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM announcements WHERE active=1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    return dict(row)

# ── Админ: список всех объявлений ─────────────────────────────────────────────
@router.get("/all", dependencies=[Depends(require_admin)])
def get_all():
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM announcements ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]

# ── Админ: создать объявление ─────────────────────────────────────────────────
@router.post("/", dependencies=[Depends(require_admin)])
def create_announcement(data: AnnouncementIn, background_tasks: BackgroundTasks):
    with get_db() as db:
        db.execute(
            "INSERT INTO announcements (title, body, type, active) VALUES (?,?,?,?)",
            (data.title, data.body, data.type, data.active)
        )

    if data.active:
        background_tasks.add_task(announce_update, data.title, data.body, data.type)
        if data.notify_email:
            background_tasks.add_task(send_announcement_to_all, data.title, data.body, data.type)

    return {"ok": True}

# ── Админ: включить/выключить ─────────────────────────────────────────────────
@router.patch("/{ann_id}/toggle", dependencies=[Depends(require_admin)])
def toggle_announcement(ann_id: int):
    with get_db() as db:
        row = db.execute("SELECT active FROM announcements WHERE id=?", (ann_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Не найдено")
        db.execute("UPDATE announcements SET active=? WHERE id=?",
                   (0 if row["active"] else 1, ann_id))
    return {"ok": True}

# ── Админ: удалить ────────────────────────────────────────────────────────────
@router.delete("/{ann_id}", dependencies=[Depends(require_admin)])
def delete_announcement(ann_id: int):
    with get_db() as db:
        db.execute("DELETE FROM announcements WHERE id=?", (ann_id,))
    return {"ok": True}
