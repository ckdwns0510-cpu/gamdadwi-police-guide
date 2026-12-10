"""감다뒤 경찰서 시민 가이드 - FastAPI + SQLite(local) / Postgres(cloud).

실행: python app.py
배포할 때는 환경변수 SESSION_SECRET, COOKIE_SECURE, TRUSTED_HOSTS,
INITIAL_ADMIN_USERNAME, INITIAL_ADMIN_PASSWORD 등을 사용하세요.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime, timezone
import difflib
import hashlib
import hmac
import html
import io
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import quote
from uuid import uuid4

import bleach
from fastapi import FastAPI, Request, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from database_adapter import DBConn, PG_ENABLED, create_db_connection, make_pg_schema
from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image, UnidentifiedImageError
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data"))).resolve()
MEDIA_DIR = DATA_DIR / "media"
DB_FILE = DATA_DIR / "guide.sqlite3"
DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

SESSION_SECRET_FILE = DATA_DIR / ".session_secret"
if os.environ.get("SESSION_SECRET"):
    SESSION_SECRET = os.environ["SESSION_SECRET"]
else:
    if not SESSION_SECRET_FILE.exists():
        SESSION_SECRET_FILE.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        try:
            SESSION_SECRET_FILE.chmod(0o600)
        except OSError:
            pass
    SESSION_SECRET = SESSION_SECRET_FILE.read_text(encoding="utf-8").strip()

app = FastAPI(title="감다뒤 경찰서 시민 가이드", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET, same_site="lax", https_only=os.getenv("COOKIE_SECURE") == "1", max_age=60*60*8)
allowed_hosts = os.environ.get("TRUSTED_HOSTS", "*").split(",")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[x.strip() for x in allowed_hosts])
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
if not PG_ENABLED:
    app.mount("/media", StaticFiles(directory=MEDIA_DIR), name="media")

views = Environment(loader=FileSystemLoader(BASE_DIR / "templates"), autoescape=select_autoescape(["html", "xml"]))
views.filters["dt"] = lambda value: (value or "").replace("T", " ")[:16]
login_attempts: dict[str, list[float]] = {}

# 제한된 HTML만 저장하여 작성자 간 HTML 스크립트 삽입을 차단합니다.
ALLOWED_TAGS = {"p", "br", "div", "h2", "h3", "h4", "strong", "b", "em", "i", "u", "s", "blockquote", "ul", "ol", "li", "a", "img", "hr", "table", "thead", "tbody", "tr", "td", "th", "code", "pre"}
ALLOWED_ATTRS = {"a": ["href", "title"], "img": ["src", "alt"], "td": ["colspan", "rowspan"], "th": ["colspan", "rowspan"]}


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def clean_html(content: str) -> str:
    content = content[:100000]
    content = bleach.clean(content, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS, protocols=["http", "https", "mailto"], strip=True)
    # 이미지 src 는 서버에 업로드한 파일만 허용합니다.
    content = re.sub(r'<img\b[^>]*\bsrc="(?!/media/[a-f0-9-]+\.(?:png|jpg|webp))[^\"]*"[^>]*>', "", content, flags=re.I)
    return content


def plain_text(markup: str) -> str:
    return re.sub(r"\s+", " ", bleach.clean(markup or "", tags=[], strip=True)).strip()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(20)
    iterations = 420000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, rounds, b_salt, b_digest = encoded.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(b_salt)
        digest = base64.urlsafe_b64decode(b_digest)
        attempted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(rounds))
        return hmac.compare_digest(attempted, digest)
    except (ValueError, TypeError):
        return False


@contextmanager
def dbconn():
    db = create_db_connection(DB_FILE)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db(initial_username: str | None = None, initial_password: str | None = None, examples: bool = True) -> None:
    with dbconn() as db:
        schema = """
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
          password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','editor')),
          is_active INTEGER NOT NULL DEFAULT 1, must_change_password INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, last_login TEXT
        );
        CREATE TABLE IF NOT EXISTS categories (
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0, is_public INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS guides (
          id INTEGER PRIMARY KEY AUTOINCREMENT, category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
          title TEXT NOT NULL, body_html TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published')),
          sort_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
          version INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS revisions (
          id INTEGER PRIMARY KEY AUTOINCREMENT, guide_id INTEGER NOT NULL REFERENCES guides(id) ON DELETE CASCADE,
          title TEXT NOT NULL, body_html TEXT NOT NULL, status TEXT NOT NULL,
          editor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
          editor_name TEXT NOT NULL, created_at TEXT NOT NULL, action TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
          actor_name TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_guide_category ON guides(category_id,sort_order);
        CREATE INDEX IF NOT EXISTS idx_revision_guide ON revisions(guide_id,id DESC);
        """
        if PG_ENABLED:
            db.executescript(make_pg_schema(schema))
            db.execute('ALTER TABLE guides ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1')
            db.executescript("""
                CREATE TABLE IF NOT EXISTS media_files (
                    filename TEXT PRIMARY KEY,
                    data BYTEA NOT NULL,
                    mime_type TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL
                );
            """)
        else:
            db.executescript(schema)
            if 'version' not in [x[1] for x in db.execute('PRAGMA table_info(guides)')]:
                db.execute('ALTER TABLE guides ADD COLUMN version INTEGER NOT NULL DEFAULT 1')
        if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            username = initial_username or os.getenv("INITIAL_ADMIN_USERNAME")
            password = initial_password or os.getenv("INITIAL_ADMIN_PASSWORD")
            if username and password:
                db.execute("INSERT INTO users (username,password_hash,role,must_change_password,created_at) VALUES (?,?, 'owner', 1, ?)", (username, hash_password(password), now()))
        if examples and not db.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
            created = now()
            cur = db.execute("INSERT INTO categories (title,sort_order,is_public,created_at,updated_at) VALUES ('사이트 이용 안내',0,1,?,?)", (created, created))
            cat_id = cur.lastrowid
            for idx, (title, body) in enumerate([
                ("시민 가이드 이용 방법", "<p>감다뒤 경찰서 시민 가이드에 오신 것을 환영합니다.</p><p>왼쪽의 주제를 선택하거나 상단 검색창에서 필요한 가이드를 찾아보세요.</p><p><strong>현재 내용은 예시입니다.</strong> 정확한 서버 안내 사항은 관리자가 작성한 내용으로 교체해 주세요.</p>"),
                ("가이드 검색 및 공유", "<p>가이드 제목이나 본문에 포함된 단어로 검색할 수 있습니다.</p><p>각 가이드에는 고유 주소가 있어 다른 시민에게 링크를 공유할 수 있습니다.</p><p><strong>현재 내용은 예시입니다.</strong></p>")
            ]):
                cur2 = db.execute("INSERT INTO guides(category_id,title,body_html,status,sort_order,created_at,updated_at) VALUES(?,?,?,'published',?,?,?)", (cat_id,title,body,idx,created,created))
                db.execute("INSERT INTO revisions(guide_id,title,body_html,status,editor_name,created_at,action) VALUES (?,?,?,'published','시스템',?,'예시 생성')", (cur2.lastrowid,title,body,created))


def log_event(db: DBConn, actor, event: str, detail: str) -> None:
    db.execute("INSERT INTO audit_logs (actor_id,actor_name,event,detail,created_at) VALUES (?,?,?,?,?)", (actor["id"],actor["username"],event,detail[:400],now()))


def get_user(request: Request):
    uid = request.session.get("uid")
    if not uid:
        return None
    with dbconn() as db:
        return db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()


def csrf_token(request: Request) -> str:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(32)
    return request.session["csrf"]


def valid_csrf(request: Request, value: str | None) -> bool:
    expected = request.session.get("csrf", "")
    return bool(expected and value and hmac.compare_digest(expected, value))


def render(request: Request, filename: str, status_code: int = 200, **ctx):
    user = ctx.pop("user", None)
    if user is None:
        user = get_user(request)
    obj = views.get_template(filename)
    return HTMLResponse(obj.render(request=request, user=user, csrf=csrf_token(request), **ctx), status_code=status_code)


def redirect(url: str):
    return RedirectResponse(url=url, status_code=303)


def require_admin(request: Request, owner_only: bool = False):
    user = get_user(request)
    if not user:
        return None, redirect("/admin/login")
    if user["must_change_password"] and request.url.path not in ("/admin/password", "/admin/logout"):
        return None, redirect("/admin/password")
    if owner_only and user["role"] != "owner":
        return None, HTMLResponse("접근 권한이 없습니다.", status_code=403)
    return user, None


def form_err(request: Request, message: str, where: str):
    request.session["flash"] = message
    return redirect(where)


def flash(request: Request):
    return request.session.pop("flash", "")


def category_list(db: DBConn, public_only: bool = False):
    if public_only:
        cats = db.execute("SELECT * FROM categories WHERE is_public=1 ORDER BY sort_order,id").fetchall()
        return [(c, db.execute("SELECT * FROM guides WHERE category_id=? AND status='published' ORDER BY sort_order,id", (c["id"],)).fetchall()) for c in cats]
    cats = db.execute("SELECT * FROM categories ORDER BY sort_order,id").fetchall()
    return [(c, db.execute("SELECT * FROM guides WHERE category_id=? ORDER BY sort_order,id", (c["id"],)).fetchall()) for c in cats]


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with dbconn() as db:
        categories = category_list(db, public_only=True)
        recently = db.execute("""SELECT g.*, c.title AS category_title FROM guides g JOIN categories c ON c.id=g.category_id
            WHERE g.status='published' AND c.is_public=1 ORDER BY g.updated_at DESC,g.id DESC LIMIT 5""").fetchall()
        total_guides = db.execute("SELECT count(*) FROM guides g JOIN categories c ON c.id=g.category_id WHERE g.status='published' AND c.is_public=1").fetchone()[0]
    return render(request, "home.html", categories=categories, recently=recently, total_guides=total_guides, active_nav="home")


@app.get("/guide/{guide_id}", response_class=HTMLResponse)
def guide_detail(request: Request, guide_id: int):
    with dbconn() as db:
        guide = db.execute("""SELECT g.*, c.title AS category_title, c.is_public FROM guides g
             JOIN categories c ON c.id=g.category_id WHERE g.id=?""", (guide_id,)).fetchone()
        categories = category_list(db, public_only=True)
    if not guide or guide["status"] != "published" or not guide["is_public"]:
        return render(request, "not_found.html", status_code=404, active_nav="guides")
    return render(request, "guide.html", guide=guide, categories=categories, active_nav="guides")


@app.get("/guides", response_class=HTMLResponse)
def guides_index(request: Request):
    with dbconn() as db:
        cats = category_list(db, public_only=True)
    return render(request, "guides.html", categories=cats, active_nav="guides")


@app.get("/search", response_class=HTMLResponse)
def search(request: Request, q: str = ""):
    q = q.strip()[:80]
    results = []
    if q:
        term = "%" + q.replace("%", "\\%").replace("_", "\\_") + "%"
        with dbconn() as db:
            items = db.execute("""SELECT g.*, c.title AS category_title FROM guides g JOIN categories c ON c.id=g.category_id
              WHERE g.status='published' AND c.is_public=1 AND (
                g.title LIKE ? ESCAPE '\\' OR c.title LIKE ? ESCAPE '\\' OR g.body_html LIKE ? ESCAPE '\\')
              ORDER BY g.updated_at DESC LIMIT 100""", (term,term,term)).fetchall()
            results = [{**dict(row), "snippet": plain_text(row["body_html"])[:125]} for row in items]
    return render(request, "search.html", q=q, results=results, active_nav="search")


@app.get("/admin/login", response_class=HTMLResponse)
def login_page(request: Request):
    user = get_user(request)
    if user:
        return redirect("/admin/password" if user["must_change_password"] else "/admin")
    return render(request, "login.html", error=flash(request))


@app.post("/admin/login")
async def login_submit(request: Request):
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return HTMLResponse("요청을 확인할 수 없습니다. 페이지를 새로고침해 주세요.", status_code=403)
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    # 메모리에 임시 실패 기록. 실서비스 다중 인스턴스는 Redis 등의 공유 저장소 권장.
    ip = request.client.host if request.client else "unknown"
    recent = [v for v in login_attempts.get(ip, []) if time.time() - v < 900]
    login_attempts[ip] = recent
    if len(recent) >= 8:
        return render(request, "login.html", status_code=429, error="로그인 시도 횟수가 초과되었습니다. 15분 후 다시 시도해 주세요.")
    with dbconn() as db:
        user = db.execute("SELECT * FROM users WHERE username=? AND is_active=1", (username,)).fetchone()
        if user and verify_password(password, user["password_hash"]):
            db.execute("UPDATE users SET last_login=? WHERE id=?", (now(), user["id"]))
            request.session.clear()
            request.session["uid"] = user["id"]
            request.session["csrf"] = secrets.token_urlsafe(32)
            login_attempts.pop(ip, None)
            return redirect("/admin/password" if user["must_change_password"] else "/admin")
    recent.append(time.time())
    return render(request, "login.html", status_code=401, error="계정 정보가 일치하지 않습니다.")


@app.post("/admin/logout")
async def logout(request: Request):
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return HTMLResponse("잘못된 요청입니다.", status_code=403)
    request.session.clear()
    return redirect("/")


@app.get("/admin/password", response_class=HTMLResponse)
def change_password_page(request: Request):
    user = get_user(request)
    if not user:
        return redirect("/admin/login")
    return render(request, "password.html", user=user, error=flash(request))


@app.post("/admin/password")
async def change_password_submit(request: Request):
    user = get_user(request)
    if not user:
        return redirect("/admin/login")
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return HTMLResponse("잘못된 요청입니다.", status_code=403)
    old, new, check = [str(form.get(k, "")) for k in ("current_password", "new_password", "confirm_password")]
    if not verify_password(old, user["password_hash"]):
        return form_err(request, "현재 비밀번호가 올바르지 않습니다.", "/admin/password")
    if len(new) < 12 or len(new) > 128:
        return form_err(request, "새 비밀번호는 12~128자로 설정해 주세요.", "/admin/password")
    if new != check:
        return form_err(request, "새 비밀번호 확인이 일치하지 않습니다.", "/admin/password")
    if new == old:
        return form_err(request, "기존 비밀번호와 다른 비밀번호를 사용해 주세요.", "/admin/password")
    with dbconn() as db:
        db.execute("UPDATE users SET password_hash=?,must_change_password=0 WHERE id=?", (hash_password(new), user["id"]))
        log_event(db, user, "비밀번호 변경", "본인 계정 비밀번호 변경")
    request.session["csrf"] = secrets.token_urlsafe(32)
    return form_err(request, "비밀번호가 변경되었습니다.", "/admin")


@app.get("/admin", response_class=HTMLResponse)
def dashboard(request: Request):
    user, stop = require_admin(request)
    if stop:
        return stop
    with dbconn() as db:
        counts = {
            "categories": db.execute("SELECT count(*) FROM categories").fetchone()[0],
            "guides": db.execute("SELECT count(*) FROM guides").fetchone()[0],
            "published": db.execute("SELECT count(*) FROM guides g JOIN categories c ON c.id=g.category_id WHERE g.status='published' AND c.is_public=1").fetchone()[0],
            "draft": db.execute("SELECT count(*) FROM guides WHERE status='draft'").fetchone()[0],
        }
        guides = db.execute("""SELECT g.*, c.title AS category_title FROM guides g JOIN categories c ON c.id=g.category_id
        ORDER BY g.updated_at DESC,g.id DESC LIMIT 7""").fetchall()
        actions = db.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 7").fetchall()
    return render(request, "dashboard.html", user=user, counts=counts, guides=guides, actions=actions, message=flash(request), admin_nav="dashboard")


@app.get("/admin/content", response_class=HTMLResponse)
def admin_content(request: Request):
    user, stop = require_admin(request)
    if stop:
        return stop
    with dbconn() as db:
        categories = category_list(db)
    return render(request, "admin_content.html", user=user, categories=categories, message=flash(request), admin_nav="content")


@app.post("/admin/category/new")
async def category_new(request: Request):
    user, stop = require_admin(request)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return Response(status_code=403)
    title = str(form.get("title", "")).strip()[:70]
    if not title:
        return form_err(request, "대분류 이름을 입력해 주세요.", "/admin/content")
    with dbconn() as db:
        order = db.execute("SELECT coalesce(max(sort_order),-1)+1 FROM categories").fetchone()[0]
        db.execute("INSERT INTO categories(title,sort_order,is_public,created_at,updated_at) VALUES (?,?,1,?,?)", (title,order,now(),now()))
        log_event(db,user,"대분류 생성",title)
    return form_err(request, "대분류를 추가했습니다.", "/admin/content")


@app.post("/admin/category/{category_id}/edit")
async def category_edit(request: Request, category_id: int):
    user, stop = require_admin(request)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return Response(status_code=403)
    title = str(form.get("title", "")).strip()[:70]
    action = str(form.get("action", "save"))
    with dbconn() as db:
        cat = db.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        if not cat:
            return form_err(request,"대분류를 찾을 수 없습니다.","/admin/content")
        if action == "delete":
            if db.execute("SELECT count(*) FROM guides WHERE category_id=?", (category_id,)).fetchone()[0]:
                return form_err(request,"소분류가 있는 대분류는 삭제할 수 없습니다. 먼저 소분류를 이동하거나 삭제해 주세요.","/admin/content")
            db.execute("DELETE FROM categories WHERE id=?", (category_id,))
            log_event(db,user,"대분류 삭제",cat["title"])
        elif action in ("up", "down"):
            direction = "<" if action == "up" else ">"
            ordering = "DESC" if action == "up" else "ASC"
            other = db.execute(f"SELECT * FROM categories WHERE sort_order {direction} ? ORDER BY sort_order {ordering},id {ordering} LIMIT 1", (cat["sort_order"],)).fetchone()
            if other:
                db.execute("UPDATE categories SET sort_order=? WHERE id=?",(other["sort_order"],cat["id"]))
                db.execute("UPDATE categories SET sort_order=? WHERE id=?",(cat["sort_order"],other["id"]))
        else:
            if not title:
                return form_err(request,"대분류 이름을 입력해 주세요.","/admin/content")
            is_public = int(form.get("is_public", "0") == "1")
            db.execute("UPDATE categories SET title=?,is_public=?,updated_at=? WHERE id=?", (title,is_public,now(),category_id))
            log_event(db,user,"대분류 변경",f"{cat['title']} → {title}")
    return redirect("/admin/content")


@app.post("/admin/guide/new")
async def guide_new(request: Request):
    user, stop = require_admin(request)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return Response(status_code=403)
    title = str(form.get("title", "")).strip()[:120]
    try:
        category_id = int(form.get("category_id", 0))
    except (ValueError,TypeError):
        category_id = 0
    if not title:
        return form_err(request,"소분류 이름을 입력해 주세요.","/admin/content")
    with dbconn() as db:
        if not db.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
            return form_err(request,"대분류를 선택해 주세요.","/admin/content")
        order = db.execute("SELECT coalesce(max(sort_order),-1)+1 FROM guides WHERE category_id=?", (category_id,)).fetchone()[0]
        created = now()
        cur = db.execute("INSERT INTO guides(category_id,title,status,sort_order,created_at,updated_at,updated_by) VALUES (?,?,'draft',?,?,?,?)", (category_id,title,order,created,created,user["id"]))
        db.execute("INSERT INTO revisions(guide_id,title,body_html,status,editor_id,editor_name,created_at,action) VALUES(?,?,?,'draft',?,?,?,'생성')", (cur.lastrowid,title,"",user["id"],user["username"],created))
        log_event(db,user,"소분류 생성",title)
        gid = cur.lastrowid
    return redirect(f"/admin/guide/{gid}/edit")


@app.get("/admin/guide/{guide_id}/edit", response_class=HTMLResponse)
def admin_edit_guide(request: Request, guide_id: int):
    user, stop = require_admin(request)
    if stop:
        return stop
    with dbconn() as db:
        guide = db.execute("SELECT * FROM guides WHERE id=?", (guide_id,)).fetchone()
        categories = db.execute("SELECT * FROM categories ORDER BY sort_order,id").fetchall()
        revisions = db.execute("SELECT * FROM revisions WHERE guide_id=? ORDER BY id DESC LIMIT 12", (guide_id,)).fetchall()
    if not guide:
        return redirect("/admin/content")
    return render(request, "admin_editor.html", user=user, guide=guide, categories=categories, revisions=revisions, message=flash(request), admin_nav="content")


@app.post("/admin/guide/{guide_id}/save")
async def guide_save(request: Request, guide_id: int):
    user, stop = require_admin(request)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request, str(form.get("csrf", ""))):
        return Response(status_code=403)
    title = str(form.get("title", "")).strip()[:120]
    body = clean_html(str(form.get("body_html", "")))
    status = str(form.get("status", "draft"))
    if status not in ("draft", "published"):
        status = "draft"
    action = str(form.get("action", "save"))
    where = f"/admin/guide/{guide_id}/edit"
    if not title:
        return form_err(request,"소분류 이름을 입력해 주세요.",where)
    try:
        category_id = int(form.get("category_id", 0))
    except (ValueError,TypeError):
        category_id = 0
    with dbconn() as db:
        guide = db.execute("SELECT * FROM guides WHERE id=?", (guide_id,)).fetchone()
        if not guide:
            return redirect("/admin/content")
        if action == "delete":
            log_event(db,user,"소분류 삭제",guide["title"])
            db.execute("DELETE FROM guides WHERE id=?", (guide_id,))
            return form_err(request,"소분류와 연결된 글을 삭제했습니다.","/admin/content")
        if action in ("up", "down"):
            direction = "<" if action == "up" else ">"
            ordering = "DESC" if action == "up" else "ASC"
            other = db.execute(f"SELECT * FROM guides WHERE category_id=? AND sort_order {direction} ? ORDER BY sort_order {ordering},id {ordering} LIMIT 1", (guide["category_id"],guide["sort_order"])).fetchone()
            if other:
                db.execute("UPDATE guides SET sort_order=? WHERE id=?", (other["sort_order"],guide_id))
                db.execute("UPDATE guides SET sort_order=? WHERE id=?", (guide["sort_order"],other["id"]))
            return redirect("/admin/content")
        if not db.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
            return form_err(request,"올바른 대분류를 선택해 주세요.",where)
        # 동시 수정: 폼이 열렸을 때와 DB 변경시간이 달라졌다면 저장 막기
        if str(form.get("loaded_version", "")) != str(guide["version"]):
            return form_err(request,"다른 관리자가 먼저 이 글을 수정했습니다. 내용을 복사해 둔 뒤 새로고침하여 최신 버전을 확인해 주세요.",where)
        changed_at = now()
        db.execute("UPDATE guides SET title=?,body_html=?,status=?,category_id=?,updated_at=?,updated_by=?,version=version+1 WHERE id=?", (title,body,status,category_id,changed_at,user["id"],guide_id))
        db.execute("INSERT INTO revisions(guide_id,title,body_html,status,editor_id,editor_name,created_at,action) VALUES (?,?,?,?,?,?,?,'저장')", (guide_id,title,body,status,user["id"],user["username"],changed_at))
        log_event(db,user,"가이드 수정",title)
    return form_err(request,"변경 사항을 저장했습니다.",where)


@app.get("/admin/guide/{guide_id}/history", response_class=HTMLResponse)
def guide_history(request: Request, guide_id: int, older: int | None = None, newer: int | None = None):
    user, stop = require_admin(request)
    if stop:
        return stop
    with dbconn() as db:
        guide = db.execute("SELECT * FROM guides WHERE id=?",(guide_id,)).fetchone()
        revisions = db.execute("SELECT * FROM revisions WHERE guide_id=? ORDER BY id DESC LIMIT 100",(guide_id,)).fetchall()
        if not guide:
            return redirect("/admin/content")
        revision_map = {x["id"]: x for x in revisions}
        old = revision_map.get(older) if older else (revisions[1] if len(revisions)>1 else None)
        new = revision_map.get(newer) if newer else (revisions[0] if revisions else None)
        diff = []
        if old and new:
            a = plain_text(old["body_html"]).splitlines() or [plain_text(old["body_html"])]
            b = plain_text(new["body_html"]).splitlines() or [plain_text(new["body_html"])]
            # 단락 단위 비교: HTML을 text로 변환 후 줄 나눔
            if len(a)<2: a = re.split(r"(?<=[.!?])\s+",plain_text(old["body_html"]))
            if len(b)<2: b = re.split(r"(?<=[.!?])\s+",plain_text(new["body_html"]))
            diff = [{"kind": "added" if line.startswith("+") else "removed" if line.startswith("-") else "same", "text":line[1:]} for line in difflib.ndiff(a,b) if not line.startswith("?")]
    return render(request,"admin_history.html",user=user,guide=guide,revisions=revisions,old=old,new=new,diff=diff,message=flash(request),admin_nav="history")


@app.post("/admin/guide/{guide_id}/restore/{revision_id}")
async def restore_guide(request: Request, guide_id: int, revision_id: int):
    user, stop = require_admin(request)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request,str(form.get("csrf", ""))):
        return Response(status_code=403)
    with dbconn() as db:
        guide = db.execute("SELECT * FROM guides WHERE id=?",(guide_id,)).fetchone()
        version = db.execute("SELECT * FROM revisions WHERE guide_id=? AND id=?",(guide_id,revision_id)).fetchone()
        if not guide or not version:
            return redirect("/admin/content")
        changed = now()
        db.execute("UPDATE guides SET title=?,body_html=?,status=?,updated_at=?,updated_by=?,version=version+1 WHERE id=?", (version["title"],version["body_html"],version["status"],changed,user["id"],guide_id))
        db.execute("INSERT INTO revisions(guide_id,title,body_html,status,editor_id,editor_name,created_at,action) VALUES(?,?,?,?,?,?,?,'복원')",(guide_id,version["title"],version["body_html"],version["status"],user["id"],user["username"],changed))
        log_event(db,user,"이전 버전 복원",f"{version['title']} · #{revision_id}")
    return form_err(request,"이전 버전으로 복원했습니다.",f"/admin/guide/{guide_id}/history")


@app.post("/admin/upload")
async def upload_image(request: Request, file: UploadFile = File(...)):
    user, stop = require_admin(request)
    if stop:
        return JSONResponse({"error":"로그인이 필요합니다."}, status_code=401)
    token = request.headers.get("x-csrf-token","")
    if not valid_csrf(request,token):
        return JSONResponse({"error":"잘못된 요청입니다."},status_code=403)
    raw = await file.read(3*1024*1024+1)
    if len(raw)>3*1024*1024:
        return JSONResponse({"error":"이미지 크기는 3MB 이하여야 합니다."},status_code=400)
    try:
        im = Image.open(io.BytesIO(raw))
        im.verify()
        im = Image.open(io.BytesIO(raw))
        if im.width*im.height>20_000_000 or im.width>6000 or im.height>6000:
            return JSONResponse({"error":"이미지 해상도가 너무 큽니다."},status_code=400)
        im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf,format="WEBP",quality=87)
    except (UnidentifiedImageError, ValueError, OSError):
        return JSONResponse({"error":"지원하지 않는 이미지 형식입니다."},status_code=400)
    filename = f"{uuid4().hex}.webp"
    with dbconn() as db:
        if PG_ENABLED:
            db.execute("INSERT INTO media_files(filename,data,mime_type,uploaded_at) VALUES (?,?,?,?)",
                       (filename, buf.getvalue(), "image/webp", now()))
        else:
            (MEDIA_DIR / filename).write_bytes(buf.getvalue())
        log_event(db,user,"이미지 업로드",filename)
    return JSONResponse({"url":f"/media/{filename}"})




if PG_ENABLED:
    @app.get("/media/{filename}")
    def stored_image(filename: str):
        # Only images saved through the authenticated upload endpoint are served.
        if not re.fullmatch(r"[a-f0-9]{32}\.webp", filename):
            return Response(status_code=404)
        with dbconn() as db:
            row = db.execute("SELECT data,mime_type FROM media_files WHERE filename=?",(filename,)).fetchone()
        if not row:
            return Response(status_code=404)
        return Response(content=bytes(row["data"]), media_type=row["mime_type"],
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/admin/users",response_class=HTMLResponse)
def admin_users(request: Request):
    user, stop = require_admin(request, owner_only=True)
    if stop:
        return stop
    with dbconn() as db:
        users = db.execute("SELECT id,username,role,is_active,must_change_password,created_at,last_login FROM users ORDER BY id").fetchall()
    return render(request,"admin_users.html",user=user,users=users,message=flash(request),admin_nav="users")


@app.post("/admin/users/new")
async def user_create(request: Request):
    user, stop = require_admin(request, owner_only=True)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request,str(form.get("csrf", ""))):
        return Response(status_code=403)
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_]{4,32}",username):
        return form_err(request,"아이디는 영문, 숫자, 밑줄로 4~32자여야 합니다.","/admin/users")
    if not 12<=len(password)<=128:
        return form_err(request,"임시 비밀번호는 12~128자로 설정해 주세요.","/admin/users")
    with dbconn() as db:
        if db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            return form_err(request,"이미 존재하는 아이디입니다.","/admin/users")
        db.execute("INSERT INTO users(username,password_hash,role,is_active,must_change_password,created_at) VALUES (?,?,'editor',1,1,?)", (username,hash_password(password),now()))
        log_event(db,user,"관리자 계정 추가",username)
    return form_err(request,"편집자 계정이 생성되었습니다. 첫 로그인 시 비밀번호 변경이 필요합니다.","/admin/users")


@app.post("/admin/users/{uid}/toggle")
async def user_toggle(request: Request, uid: int):
    user, stop = require_admin(request, owner_only=True)
    if stop:
        return stop
    form = await request.form()
    if not valid_csrf(request,str(form.get("csrf", ""))):
        return Response(status_code=403)
    with dbconn() as db:
        target = db.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()
        if not target or target["role"]=="owner" or target["id"]==user["id"]:
            return form_err(request,"해당 계정의 상태를 변경할 수 없습니다.","/admin/users")
        db.execute("UPDATE users SET is_active=? WHERE id=?", (1-target["is_active"],uid))
        log_event(db,user,"관리자 계정 상태 변경",f"{target['username']} / {'활성' if not target['is_active'] else '비활성'}")
    return redirect("/admin/users")


@app.get("/admin/history",response_class=HTMLResponse)
def admin_history_index(request: Request):
    user, stop = require_admin(request)
    if stop:
        return stop
    with dbconn() as db:
        logs = db.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 100").fetchall()
        versions = db.execute("""SELECT r.guide_id,g.title AS current_title,max(r.id) AS revision_id,count(*) AS version_count
          FROM revisions r JOIN guides g ON g.id=r.guide_id GROUP BY r.guide_id ORDER BY revision_id DESC LIMIT 100""").fetchall()
    return render(request,"admin_history_index.html",user=user,logs=logs,versions=versions,admin_nav="history")


@app.exception_handler(404)
async def not_found(request: Request, exc):
    return render(request,"not_found.html",status_code=404)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/admin") else "no-cache"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
    return response


@asynccontextmanager
async def lifespan(application: FastAPI):
    init_db()
    yield

app.router.lifespan_context = lifespan

if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
