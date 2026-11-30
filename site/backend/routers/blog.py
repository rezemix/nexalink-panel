# backend/routers/blog.py
import re
from datetime import datetime
from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks
from pydantic import BaseModel
from typing import Optional

from database import get_db
from routers.admin import require_admin
from services.telegram_channel import announce_blog_post

router = APIRouter()


def make_slug(title: str) -> str:
    """Генерируем slug из заголовка."""
    slug = title.lower()
    slug = re.sub(r'[а-яё]', lambda m: {
        'а':'a','б':'b','в':'v','г':'g','д':'d','е':'e','ё':'yo','ж':'zh',
        'з':'z','и':'i','й':'y','к':'k','л':'l','м':'m','н':'n','о':'o',
        'п':'p','р':'r','с':'s','т':'t','у':'u','ф':'f','х':'kh','ц':'ts',
        'ч':'ch','ш':'sh','щ':'sch','ъ':'','ы':'y','ь':'','э':'e','ю':'yu',
        'я':'ya'
    }.get(m.group(), m.group()), slug)
    slug = re.sub(r'[^a-z0-9]+', '-', slug)
    slug = slug.strip('-')
    return slug[:80]


class PostIn(BaseModel):
    title:     str
    excerpt:   str
    body:      str
    cover:     Optional[str] = ""
    tags:      Optional[str] = ""
    published: int = 0
    slug:      Optional[str] = None


# ── Публичные ─────────────────────────────────────────────────────────────────

@router.get("/")
def list_posts(limit: int = 20, offset: int = 0):
    """Список опубликованных статей."""
    with get_db() as db:
        rows = db.execute("""
            SELECT id, slug, title, excerpt, tags, cover, views, created_at
            FROM blog_posts WHERE published=1
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()
        total = db.execute(
            "SELECT COUNT(*) FROM blog_posts WHERE published=1"
        ).fetchone()[0]
    return {"posts": [dict(r) for r in rows], "total": total}


@router.get("/recent")
def recent_posts(limit: int = 3):
    """Последние статьи для главной страницы."""
    with get_db() as db:
        rows = db.execute("""
            SELECT id, slug, title, excerpt, tags, cover, created_at
            FROM blog_posts WHERE published=1
            ORDER BY created_at DESC LIMIT ?
        """, (limit,)).fetchall()
    return [dict(r) for r in rows]


@router.get("/{slug}")
def get_post(slug: str):
    """Получить статью по slug."""
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM blog_posts WHERE slug=? AND published=1", (slug,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Статья не найдена")
        # Увеличиваем счётчик просмотров
        db.execute("UPDATE blog_posts SET views=views+1 WHERE slug=?", (slug,))
    return dict(row)


# ── Админ ─────────────────────────────────────────────────────────────────────

@router.get("/admin/all", dependencies=[Depends(require_admin)])
def admin_list_posts():
    with get_db() as db:
        rows = db.execute("""
            SELECT id, slug, title, published, views, created_at
            FROM blog_posts ORDER BY id DESC
        """).fetchall()
    return [dict(r) for r in rows]


@router.post("/admin/", dependencies=[Depends(require_admin)])
def create_post(data: PostIn, background_tasks: BackgroundTasks):
    slug = data.slug or make_slug(data.title)
    # Проверка уникальности slug
    with get_db() as db:
        exists = db.execute(
            "SELECT id FROM blog_posts WHERE slug=?", (slug,)
        ).fetchone()
        if exists:
            slug = f"{slug}-{int(datetime.now().timestamp())}"
        db.execute("""
            INSERT INTO blog_posts (slug, title, excerpt, body, cover, tags, published)
            VALUES (?,?,?,?,?,?,?)
        """, (slug, data.title, data.excerpt, data.body,
              data.cover, data.tags, data.published))

    if data.published:
        background_tasks.add_task(announce_blog_post, data.title, data.excerpt, slug)

    return {"ok": True, "slug": slug}


@router.put("/admin/{post_id}", dependencies=[Depends(require_admin)])
def update_post(post_id: int, data: PostIn, background_tasks: BackgroundTasks):
    with get_db() as db:
        old = db.execute(
            "SELECT published, slug FROM blog_posts WHERE id=?", (post_id,)
        ).fetchone()
        was_published = bool(old["published"]) if old else False
        db.execute("""
            UPDATE blog_posts SET
                title=?, excerpt=?, body=?, cover=?, tags=?,
                published=?, updated_at=datetime('now')
            WHERE id=?
        """, (data.title, data.excerpt, data.body, data.cover,
              data.tags, data.published, post_id))

    # Постим в канал только при переходе черновика в опубликованное состояние —
    # не при каждом редактировании уже опубликованной статьи.
    if data.published and not was_published and old:
        background_tasks.add_task(announce_blog_post, data.title, data.excerpt, old["slug"])

    return {"ok": True}


@router.patch("/admin/{post_id}/toggle", dependencies=[Depends(require_admin)])
def toggle_post(post_id: int, background_tasks: BackgroundTasks):
    with get_db() as db:
        row = db.execute(
            "SELECT published, title, excerpt, slug FROM blog_posts WHERE id=?", (post_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404)
        new_published = 0 if row["published"] else 1
        db.execute(
            "UPDATE blog_posts SET published=? WHERE id=?",
            (new_published, post_id)
        )

    if new_published:
        background_tasks.add_task(announce_blog_post, row["title"], row["excerpt"], row["slug"])

    return {"ok": True}


@router.delete("/admin/{post_id}", dependencies=[Depends(require_admin)])
def delete_post(post_id: int):
    with get_db() as db:
        db.execute("DELETE FROM blog_posts WHERE id=?", (post_id,))
    return {"ok": True}
