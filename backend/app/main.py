import asyncio
import json
import logging
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.ext.asyncio import AsyncSession

from . import crud, schemas
from .config import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    EVENT_COUNT,
    GRIDBOARD_REGISTRATION_CODE,
    NODE_ID,
    SESSION_HTTPS_ONLY,
    SESSION_SECRET,
    VALID_ROOMS,
)
from .crud import search_registrations_async
from .events_config import get_event_metadata
from .grid_config import GRID_EVENTS, parse_event_identifier
from .db import (
    AsyncSessionLocal,
    get_db,
    init_db,
)
from .gridlog import log_state_change
from .pubsub import cache, close_redis, init_redis, publish_admin_event, publish_event_metadata_update, publish_final_winner_update, publish_gridboard_update, publish_settings_update, publish_update, redis_listener

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
FRONTEND_DIR = os.path.join(PROJECT_ROOT, "frontend")
STATIC_DIR = os.path.join(PROJECT_ROOT, "static")
FRONTEND = os.path.join(FRONTEND_DIR, "index.html")
GRIDBOARD_FRONTEND = os.path.join(FRONTEND_DIR, "gridboard.html")
MOD_FRONTEND = os.path.join(FRONTEND_DIR, "moderator.html")
LOGIN_FRONTEND = os.path.join(FRONTEND_DIR, "mod.html")
ADMIN_FRONTEND = os.path.join(FRONTEND_DIR, "admin.html")
HEADER_TEXT_KEY = "header_text"
DEFAULT_HEADER_TEXT = "LEADERBOARD : TAMS 2026"


_LOGIN_MAX_ATTEMPTS = 8
_LOGIN_WINDOW_SECONDS = 60.0
_login_attempts: dict[str, list[float]] = defaultdict(list)


def _check_login_rate(key: str) -> bool:
    now = time.monotonic()
    attempts = [t for t in _login_attempts[key] if now - t < _LOGIN_WINDOW_SECONDS]
    _login_attempts[key] = attempts
    return len(attempts) < _LOGIN_MAX_ATTEMPTS


def _record_failed_login(key: str) -> None:
    _login_attempts[key].append(time.monotonic())


async def current_settings(db: AsyncSession) -> dict[str, str]:
    return {"header_text": await crud.get_setting(db, HEADER_TEXT_KEY) or DEFAULT_HEADER_TEXT}


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    return peer


async def event_metadata_with_details(db: AsyncSession) -> list[dict]:
    details = await crud.list_event_details(db)
    events = []
    for i in range(1, EVENT_COUNT + 1):
        meta = get_event_metadata(i)
        detail = details.get(i)
        grid = GRID_EVENTS.get(i) or {}
        meta["venue"] = grid.get("venue") or (detail.venue if detail else "")
        meta["grid_event"] = grid.get("event") or ""
        meta["building"] = grid.get("building") or ""
        events.append(meta)
    return events


async def audit(
    db: AsyncSession,
    request: Request,
    action: str,
    *,
    user=None,
    event_id: int | None = None,
    target_username: str | None = None,
    old_value: str | None = None,
    new_value: str | None = None,
    status: str = "success",
    metadata: dict | None = None,
) -> None:
    await crud.log_audit_action(
        db,
        username=user.username if user else None,
        role=user.role if user else None,
        ip_address=client_ip(request),
        action=action,
        event_id=event_id,
        target_username=target_username,
        old_value=old_value,
        new_value=new_value,
        status=status,
        metadata=metadata,
    )


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocket]] = {r: set() for r in VALID_ROOMS}
        self._gridboards: dict[str, set[WebSocket]] = {}
        self._admins: set[WebSocket] = set()
        self._client_types: dict[WebSocket, str] = {}

    async def connect(self, room: str, ws: WebSocket, client_type: str = "public") -> None:
        await ws.accept()
        self._rooms[room].add(ws)
        self._client_types[ws] = client_type

    def disconnect(self, room: str, ws: WebSocket) -> None:
        self._rooms[room].discard(ws)
        self._client_types.pop(ws, None)

    async def connect_gridboard(self, board_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._gridboards.setdefault(board_id, set()).add(ws)

    def disconnect_gridboard(self, board_id: str, ws: WebSocket) -> None:
        self._gridboards.get(board_id, set()).discard(ws)

    async def disconnect_gridboard_all(self, board_id: str) -> None:
        conns = list(self._gridboards.get(board_id, set()))
        for ws in conns:
            try:
                await ws.close(code=4002, reason="Disconnected by administrator")
            except Exception:
                pass
        self._gridboards[board_id] = set()

    async def broadcast_gridboard(self, board_id: str, message: str) -> None:
        dead: set[WebSocket] = set()
        for ws in list(self._gridboards.get(board_id, set())):
            try:
                await ws.send_text(message)
            except Exception:
                dead.add(ws)
        self._gridboards.get(board_id, set()).difference_update(dead)

    async def broadcast_all_gridboards(self, message: str) -> None:
        for board_id in list(self._gridboards):
            await self.broadcast_gridboard(board_id, message)

    async def connect_admin(self, ws: WebSocket) -> None:
        await ws.accept()
        self._admins.add(ws)

    def disconnect_admin(self, ws: WebSocket) -> None:
        self._admins.discard(ws)

    async def broadcast_admin(self, message: str) -> None:
        dead: set[WebSocket] = set()
        for ws in list(self._admins):
            try:
                await ws.send_text(message)
            except Exception:
                dead.add(ws)
        self._admins.difference_update(dead)

    async def broadcast(self, room: str, message: str) -> None:
        dead: set[WebSocket] = set()
        for ws in list(self._rooms.get(room, set())):
            try:
                await ws.send_text(message)
            except Exception:
                dead.add(ws)
        for ws in dead:
            self._rooms[room].discard(ws)

    def counts(self) -> dict[str, int]:
        return {
            "public_leaderboards": sum(client_type == "public" for client_type in self._client_types.values()),
            "moderator_dashboards": sum(client_type == "moderator" for client_type in self._client_types.values()),
            "gridboards": sum(len(conns) for conns in self._gridboards.values()),
            "admin_dashboards": len(self._admins),
            "total": sum(len(conns) for conns in self._rooms.values()) + sum(len(conns) for conns in self._gridboards.values()) + len(self._admins),
        }

    def connected_boards(self) -> set[int]:
        return {int(board_id) for board_id, conns in self._gridboards.items() if conns}


manager = ConnectionManager()

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting TAMS Leaderboard node: %s", NODE_ID)
    await init_db()
    async with AsyncSessionLocal() as db:
        if ADMIN_USERNAME and ADMIN_PASSWORD:
            await crud.ensure_admin(db, ADMIN_USERNAME, ADMIN_PASSWORD)
        else:
            logger.warning("set ADMIN_USERNAME and ADMIN_PASSWORD")
        for i in range(1, EVENT_COUNT + 1):
            cache.set(str(i), await crud.fetch_event_leaderboard(db, i))
    await init_redis()
    task = asyncio.create_task(redis_listener(manager), name="redis-listener")
    yield
    task.cancel()
    try:
        await asyncio.wait_for(task, timeout=3.0)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass
    await close_redis()
    logger.info("Shutdown complete")


app = FastAPI(title="TAMS Leaderboard", version="3.0.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET, https_only=SESSION_HTTPS_ONLY, same_site="lax")
logger.info("Session config: https_only=%s secret_len=%d", SESSION_HTTPS_ONLY, len(str(SESSION_SECRET)))


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    return response

try:
    os.makedirs(os.path.join(STATIC_DIR, "events"), exist_ok=True)
except Exception as e:
    logger.warning("Could not create static directory: %s", e)

if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def user_summary(user) -> dict:
    d = {"id": user.id, "username": user.username, "role": user.role, "event_id": user.event_id}
    if hasattr(user, "gridboard_id"):
        d["gridboard_id"] = user.gridboard_id
    return d


async def current_user(request: Request, db: AsyncSession = Depends(get_db)):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    user = await crud.get_user(db, user_id)
    if user is None or not user.active:
        request.session.clear()
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


async def require_admin(user=Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
        logger.warning("Rejected cross-site request: origin=%s expected=%s", origin, f"{request.url.scheme}://{request.headers.get('host')}")
        raise HTTPException(status_code=403, detail="Cross-site request rejected")

_NO_CACHE = {"Cache-Control": "no-cache"}


def gridboard_event_summary(board) -> dict[str, str | int | None]:
    grid = GRID_EVENTS.get(board.event_id) or {}
    return {
        "event_id": board.event_id,
        "event_name": grid.get("event") or (f"Event {board.event_id}" if board.event_id else ""),
        "venue": board.venue or grid.get("venue") or "",
        "building": grid.get("building") or "",
    }


def serialize_gridboard(board, connected: bool) -> dict:
    return {
        "id": board.id,
        "display_name": board.display_name or f"Gridboard {board.id}",
        "mode": board.current_mode,
        "config": board.current_config,
        "last_seen": board.last_seen.isoformat() if board.last_seen else None,
        "connected": connected,
        **gridboard_event_summary(board),
        "venue": board.venue or "",
    }


@app.get("/")
async def serve_ui():
    return FileResponse(FRONTEND, headers=_NO_CACHE)


@app.get("/gridboard")
async def serve_gridboard():
    return FileResponse(GRIDBOARD_FRONTEND, headers=_NO_CACHE)


@app.get("/gridboard/{event_slug}")
async def serve_event_gridboard(event_slug: str):
    return FileResponse(GRIDBOARD_FRONTEND, headers=_NO_CACHE)


@app.get("/login")
async def serve_login():
    return FileResponse(LOGIN_FRONTEND, headers=_NO_CACHE)


@app.get("/moderator")
async def serve_moderator(user=Depends(current_user)):
    if user.role != "moderator":
        raise HTTPException(status_code=403, detail="Moderator access required")
    return FileResponse(MOD_FRONTEND, headers=_NO_CACHE)


@app.get("/admin")
async def serve_admin(_=Depends(require_admin)):
    return FileResponse(ADMIN_FRONTEND, headers=_NO_CACHE)


@app.get("/api/events")
async def events(db: AsyncSession = Depends(get_db)):
    return await event_metadata_with_details(db)


@app.get("/api/registrations/search")
async def registrations_search(q: str = "", limit: int = 8):
    limit = max(1, min(limit, 25))
    return await search_registrations_async(q, limit=limit)


@app.get("/api/settings")
async def get_settings(db: AsyncSession = Depends(get_db)):
    return await current_settings(db)


@app.put("/admin/settings")
async def update_settings(body: schemas.SettingsUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    old_text = await crud.get_setting(db, HEADER_TEXT_KEY) or DEFAULT_HEADER_TEXT
    await crud.set_setting(db, HEADER_TEXT_KEY, body.header_text.strip())
    await audit(db, request, "SETTINGS_UPDATE", user=user, old_value=old_text, new_value=body.header_text.strip(), metadata={"setting": HEADER_TEXT_KEY})
    settings = await current_settings(db)
    await publish_settings_update(settings)
    return settings


@app.put("/admin/events/{event_id}/venue")
async def update_event_venue(event_id: int, body: schemas.EventVenueUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    if event_id < 1 or event_id > EVENT_COUNT:
        raise HTTPException(status_code=404, detail="Event not found")
    details = await crud.list_event_details(db)
    old_venue = details.get(event_id).venue if details.get(event_id) else ""
    detail = await crud.set_event_venue(db, event_id, body.venue)
    await audit(db, request, "EVENT_VENUE_UPDATE", user=user, event_id=event_id, old_value=old_venue, new_value=detail.venue)
    await publish_event_metadata_update(await event_metadata_with_details(db))
    await publish_admin_event({"event": "events_changed", "event_id": event_id})
    return {"event_id": event_id, "venue": detail.venue}


@app.get("/connections")
async def connections(_=Depends(require_admin)):
    return manager.counts()


@app.post("/login")
async def login(body: schemas.LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    require_same_origin(request)
    rate_key = f"{body.username.lower()}|{request.client.host if request.client else '?'}"
    if not _check_login_rate(rate_key):
        await audit(db, request, "LOGIN_RATE_LIMITED", user=None, target_username=body.username, status="failed")
        logger.warning("Rate limited login: user=%s ip=%s", body.username, request.client.host if request.client else "?")
        raise HTTPException(status_code=429, detail="Too many attempts. Try again shortly.")
    user = await crud.get_user_by_username(db, body.username)
    if user is None or not user.active or not crud.verify_password(body.password, user.password_hash):
        _record_failed_login(rate_key)
        await audit(db, request, "LOGIN_FAILED", user=None, target_username=body.username, status="failed")
        logger.warning("Failed login: user=%s ip=%s", body.username, request.client.host if request.client else "?")
        raise HTTPException(status_code=401, detail="Invalid username or password")
    _login_attempts.pop(rate_key, None)
    request.session.clear()
    request.session["user_id"] = user.id
    await audit(db, request, "LOGIN_SUCCESS", user=user)
    logger.info("Login success: user=%s role=%s ip=%s", user.username, user.role, request.client.host if request.client else "?")
    return user_summary(user)


@app.post("/auth/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    require_same_origin(request)
    user = None
    user_id = request.session.get("user_id")
    if user_id:
        user = await crud.get_user(db, user_id)
    await audit(db, request, "LOGOUT", user=user)
    request.session.clear()
    return {"status": "ok"}


@app.get("/auth/me")
async def me(user=Depends(current_user)):
    return user_summary(user)


@app.get("/admin/moderators")
async def moderators(db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    return [user_summary(user) | {"active": user.active} for user in await crud.list_moderators(db)]


@app.get("/admin/audit-logs")
async def audit_logs(db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    logs = await crud.list_audit_logs(db)
    return [
        {
            "id": log.id,
            "timestamp": log.timestamp.isoformat(),
            "username": log.username or log.moderator_username,
            "role": log.role,
            "ip_address": log.ip_address,
            "moderator_username": log.moderator_username,
            "action": log.action,
            "event_id": log.event_id,
            "target_username": log.target_username,
            "old_value": log.old_value,
            "new_value": log.new_value,
            "status": log.status,
            "metadata": log.metadata_json,
        }
        for log in logs
    ]


@app.post("/admin/moderators")
async def create_moderator(body: schemas.ModeratorCreateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    try:
        moderator = await crud.create_moderator(db, body.username, body.password, body.event_id)
        await audit(db, request, "MODERATOR_CREATE", user=user, event_id=body.event_id, target_username=body.username)
        return user_summary(moderator)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.patch("/admin/moderators/{moderator_id}")
async def change_moderator(moderator_id: int, body: schemas.ModeratorUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    moderator = await crud.get_user(db, moderator_id)
    if moderator is None or moderator.role != "moderator":
        raise HTTPException(status_code=404, detail="Moderator not found")
    old_active = moderator.active
    moderator = await crud.update_moderator(db, moderator, password=body.password, active=body.active)
    await audit(
        db,
        request,
        "MODERATOR_UPDATE",
        user=user,
        event_id=moderator.event_id,
        target_username=moderator.username,
        old_value=f"active={old_active}",
        new_value=f"active={moderator.active}; password_updated={bool(body.password)}",
    )
    return user_summary(moderator) | {"active": moderator.active}


@app.websocket("/ws/admin")
async def admin_ws(websocket: WebSocket):
    user_id = websocket.session.get("user_id") if hasattr(websocket, "session") else None
    if not user_id:
        await websocket.close(code=4001)
        return
    async with AsyncSessionLocal() as db:
        user = await crud.get_user(db, user_id)
        if user is None or user.role != "admin" or not user.active:
            await websocket.close(code=4003)
            return
        boards = await crud.list_gridboards(db)
    await manager.connect_admin(websocket)
    try:
        await websocket.send_text(json.dumps({
            "type": "admin_event",
            "event": "gridboards_snapshot",
            "boards": [serialize_gridboard(board, board.id in manager.connected_boards()) for board in boards],
            "counts": manager.counts(),
        }))
        while True:
            text_msg = await websocket.receive_text()
            if text_msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect_admin(websocket)


@app.websocket("/ws/{room}")
async def ws_endpoint(room: str, websocket: WebSocket, client: str = "public"):
    if room not in VALID_ROOMS:
        await websocket.close(code=4004)
        return
    await manager.connect(room, websocket, "moderator" if client == "moderator" else "public")
    try:
        if room == "gridboard":
            snapshot = json.dumps({
                "type": "full_update",
                "event_id": None,
                "events": cache.all_events(),
            })
        else:
            snapshot = json.dumps({"type": "update", "data": cache.get(room)})
        await websocket.send_text(snapshot)
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(room, websocket)


@app.websocket("/ws/gridboard/{board_id}")
async def gridboard_ws(board_id: int, websocket: WebSocket):
    if not 1 <= board_id:
        await websocket.close(code=4004)
        return
    connection_id = websocket.query_params.get("conn")
    if not connection_id:
        await websocket.close(code=4001, reason="Connection identifier required")
        return
    async with AsyncSessionLocal() as db:
        board = await crud.reconnect_gridboard(db, board_id, connection_id)
        if board is None:
            await websocket.close(code=4001, reason="Invalid connection")
            logger.warning("Rejected gridboard connection: board=%d from %s", board_id, websocket.client.host if websocket.client else "?")
            return
        settings = await current_settings(db)
    await manager.connect_gridboard(str(board_id), websocket)
    await publish_admin_event({"event": "gridboard_presence", "board_id": board.id, "connected": True, "counts": manager.counts()})
    try:
        await websocket.send_text(json.dumps({
            "type": "board_config",
            "state": {"id": board.id, "mode": board.current_mode, "config": board.current_config},
            "events": cache.all_events(),
            "settings": settings,
        }))
        while True:
            text_msg = await websocket.receive_text()
            if text_msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect_gridboard(str(board_id), websocket)
        await publish_admin_event({"event": "gridboard_presence", "board_id": board_id, "connected": board_id in manager.connected_boards(), "counts": manager.counts()})


@app.post("/moderator/update")
async def moderator_update(body: schemas.UpdateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(current_user)):
    require_same_origin(request)
    if not user.active or user.role != "moderator" or user.event_id != body.event_id:
        request.session.clear()
        logger.warning("BLOCKED score upsert: username=%r role=%r active=%r (deactivated or unauthorized)", user.username, user.role, user.active)
        raise HTTPException(status_code=403, detail="You can only update your assigned event")
    try:
        action, old_val, new_val = await crud.upsert_score_with_audit(
            db,
            moderator_username=user.username,
            username=body.username,
            event_id=body.event_id,
            score=body.score,
            ip_address=client_ip(request),
            school=body.school,
        )
        event_data = await crud.fetch_event_leaderboard(db, body.event_id)
        payload = json.dumps({
            "event_id": body.event_id,
            "event_data": event_data,
        })
        await publish_update(payload)
        logger.info("Updated %s event=%d score=%d by mod=%s", body.username, body.event_id, body.score, user.username)
        return {"status": "ok", "username": body.username, "event_id": body.event_id, "score": body.score, "action": action}
    except Exception:
        logger.exception("Update failed")
        raise HTTPException(status_code=500, detail="INTERNAL SERVER ERROR")


@app.post("/moderator/rename-team")
async def moderator_rename_team(body: schemas.TeamRenameRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(current_user)):
    require_same_origin(request)
    if not user.active or user.role != "moderator" or user.event_id != body.event_id:
        request.session.clear()
        logger.warning("BLOCKED team rename: username=%r role=%r active=%r (deactivated or unauthorized)", user.username, user.role, user.active)
        raise HTTPException(status_code=403, detail="You can only update your assigned event")
    try:
        await crud.rename_team_with_audit(
            db,
            moderator_username=user.username,
            old_username=body.old_username,
            new_username=body.new_username,
            event_id=body.event_id,
            ip_address=client_ip(request),
        )
        event_data = await crud.fetch_event_leaderboard(db, body.event_id)
        payload = json.dumps({
            "event_id": body.event_id,
            "event_data": event_data,
        })
        await publish_update(payload)
        logger.info("Renamed team %s to %s event=%d by mod=%s", body.old_username, body.new_username, body.event_id, user.username)
        return {"status": "ok", "old_username": body.old_username, "new_username": body.new_username, "event_id": body.event_id}
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err))
    except Exception:
        logger.exception("Rename failed")
        raise HTTPException(status_code=500, detail="INTERNAL SERVER ERROR")


@app.post("/moderator/delete")
async def moderator_delete(body: schemas.ScoreDeleteRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(current_user)):
    require_same_origin(request)
    if not user.active or user.role != "moderator" or user.event_id != body.event_id:
        request.session.clear()
        logger.warning("BLOCKED score delete: username=%r role=%r active=%r", user.username, user.role, user.active)
        raise HTTPException(status_code=403, detail="You can only delete entries from your assigned event")
    try:
        deleted = await crud.delete_score_with_audit(
            db,
            moderator_username=user.username,
            username=body.username,
            event_id=body.event_id,
            ip_address=client_ip(request),
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Entry not found")
        event_data = await crud.fetch_event_leaderboard(db, body.event_id)
        payload = json.dumps({
            "event_id": body.event_id,
            "event_data": event_data,
        })
        await publish_update(payload)
        logger.info("Deleted %s event=%d by mod=%s", body.username, body.event_id, user.username)
        return {"status": "ok", "username": body.username, "event_id": body.event_id}
    except HTTPException:
        raise
    except Exception:
        logger.exception("Delete failed")
        raise HTTPException(status_code=500, detail="INTERNAL SERVER ERROR")


@app.get("/admin/gridboards")
async def gridboards(db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    connected = manager.connected_boards()
    boards = await crud.list_gridboards(db)
    return [serialize_gridboard(board, board.id in connected) for board in boards]


@app.get("/api/gridboard/groups")
async def gridboard_groups(db: AsyncSession = Depends(get_db)):
    connected = manager.connected_boards()
    boards = await crud.list_gridboards(db)

    events: dict[int, dict] = {}
    for i in range(1, EVENT_COUNT + 1):
        grid = GRID_EVENTS.get(i) or {}
        events[i] = {
            "event_id": i,
            "name": grid.get("event") or f"Event {i}",
            "venue": grid.get("venue") or "",
            "building": grid.get("building") or "",
            "board_ids": [],
        }

    venues: dict[str, dict] = {}
    venue_name_for_event: dict[int, str] = {}

    for b in boards:
        e = events.get(b.event_id)
        if e:
            e["board_ids"].append(b.id)
        venue_name = (b.venue or "").strip()
        venue_for_board = venue_name
        if not venue_for_board and e:
            venue_for_board = (e["venue"] or "").strip()
        if venue_for_board:
            v = venues.setdefault(venue_for_board, {"venue": venue_for_board, "board_ids": [], "event_ids": []})
            v["board_ids"].append(b.id)
            if b.event_id and (b.event_id not in v["event_ids"]):
                v["event_ids"].append(b.event_id)
            if b.event_id:
                venue_name_for_event[b.event_id] = venue_for_board

    all_board_ids = [b.id for b in boards]
    return {
        "boards": [serialize_gridboard(b, b.id in connected) for b in boards],
        "events": [e for e in events.values()],
        "venues": [v for v in venues.values()],
        "all_board_ids": all_board_ids,
    }


@app.post("/api/gridboard/event-register")
async def register_event_gridboard(body: schemas.GridboardEventConnectRequest, request: Request, db: AsyncSession = Depends(get_db)):
    event_id = parse_event_identifier(body.event)
    if event_id is None:
        await audit(db, request, "GRIDBOARD_EVENT_REJECTED", target_username=body.event, status="failed")
        raise HTTPException(status_code=404, detail="Event not found")
    grid = GRID_EVENTS.get(event_id) or {}
    name = grid.get("event") or ""
    display_name = f"Event {event_id} - {name}" if name else f"Event {event_id}"
    board = await crud.create_gridboard_for_event(db, event_id, display_name)
    if board.venue is None and grid.get("venue"):
        board.venue = str(grid["venue"]).strip()
        await db.commit()
    await publish_admin_event({"event": "gridboards_changed", "board_id": board.id, "counts": manager.counts()})
    logger.info("Gridboard auto-connected: id=%d event=%d name=%s", board.id, event_id, board.display_name)
    return {
        "gridboard_id": board.id,
        "display_name": board.display_name,
        "connection_id": board.connection_id,
        "mode": board.current_mode,
        "config": board.current_config,
        **gridboard_event_summary(board),
    }


@app.post("/api/gridboard/connect")
async def connect_gridboard(body: schemas.GridboardConnectRequest, request: Request, db: AsyncSession = Depends(get_db)):
    if GRIDBOARD_REGISTRATION_CODE and body.registration_code != GRIDBOARD_REGISTRATION_CODE:
        await audit(db, request, "GRIDBOARD_CONNECT_REJECTED", target_username=body.display_name, status="failed")
        raise HTTPException(status_code=403, detail="Invalid gridboard registration code")
    board = await crud.create_gridboard_connection(db, body.display_name)
    await publish_admin_event({"event": "gridboards_changed", "board_id": board.id, "counts": manager.counts()})
    logger.info("Gridboard connected: id=%d name=%s", board.id, board.display_name)
    return {
        "gridboard_id": board.id,
        "display_name": board.display_name,
        "connection_id": board.connection_id,
        "mode": board.current_mode,
        "config": board.current_config,
    }


@app.get("/api/gridboard/status")
async def gridboard_status(conn: str, db: AsyncSession = Depends(get_db)):
    board = await crud.get_gridboard_by_connection(db, conn)
    if board is None:
        raise HTTPException(status_code=404, detail="Invalid connection")
    return {
        "gridboard_id": board.id,
        "display_name": board.display_name,
        "mode": board.current_mode,
        "config": board.current_config,
    }


@app.delete("/admin/gridboards/{board_id}/disconnect")
async def disconnect_gridboard(board_id: int, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    board = await crud.disconnect_gridboard(db, board_id)
    if board is None:
        raise HTTPException(status_code=404, detail="Gridboard not found")
    await manager.disconnect_gridboard_all(str(board_id))
    await audit(db, request, "GRIDBOARD_DISCONNECT", user=user, metadata={"board_id": board_id, "display_name": board.display_name})
    await publish_admin_event({"event": "gridboards_changed", "board_id": board_id, "counts": manager.counts()})
    logger.info("Gridboard disconnected: id=%d name=%s", board_id, board.display_name)
    return {"status": "ok"}


@app.put("/admin/gridboards/bulk")
async def bulk_configure_gridboards(body: schemas.GridboardUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    if not body.board_ids:
        raise HTTPException(status_code=400, detail="Select at least one gridboard")
    config = body.model_dump(exclude={"mode", "board_ids"}, exclude_none=True)
    results = []
    failed = []
    for board_id in body.board_ids:
        try:
            old = await crud.gridboard_state(db, board_id)
            board = await crud.update_gridboard(db, board_id, body.mode, config)
        except Exception as exc:
            failed.append({"id": board_id, "error": str(exc)})
            log_state_change(
                board_id=board_id,
                event_id=getattr(board, "event_id", None) if "board" in locals() else None,
                venue=getattr(board, "venue", None) if "board" in locals() else None,
                new_mode=body.mode, new_config=config,
                operation="bulk_configure", source="admin", scheduled_time=body.start_time,
                status="failed", error=str(exc),
            )
            continue
        state = {"id": board.id, "mode": board.current_mode, "config": board.current_config}
        await publish_gridboard_update(board.id, state)
        results.append(state)
        log_state_change(
            board_id=board_id,
            event_id=board.event_id,
            venue=board.venue,
            prev_mode=old.current_mode, prev_config=old.current_config,
            new_mode=board.current_mode, new_config=board.current_config,
            operation="bulk_configure", source="admin", scheduled_time=body.start_time,
        )
    await audit(
        db,
        request,
        "GRIDBOARD_BULK_UPDATE",
        user=user,
        new_value=body.mode,
        status="partial" if failed else "success",
        metadata={"board_ids": body.board_ids, "updated": [r["id"] for r in results], "failed": failed, "config": config},
    )
    await publish_admin_event({"event": "gridboards_changed", "counts": manager.counts()})
    return {"updated": results, "failed": failed}


@app.put("/admin/gridboards/{board_id}")
async def configure_gridboard(board_id: int, body: schemas.GridboardUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), user=Depends(require_admin)):
    require_same_origin(request)
    old = await crud.gridboard_state(db, board_id)
    old_mode = old.current_mode
    config = body.model_dump(exclude={"mode", "board_ids"}, exclude_none=True)
    board = await crud.update_gridboard(db, board_id, body.mode, config)
    state = {"id": board.id, "mode": board.current_mode, "config": board.current_config}
    await publish_gridboard_update(board_id, state)
    if body.mode == "final_winner":
        await publish_final_winner_update(body.final_winners)
    await audit(
        db,
        request,
        "GRIDBOARD_UPDATE",
        user=user,
        old_value=old_mode,
        new_value=body.mode,
        metadata={"board_id": board_id, "config": config},
    )
    await publish_admin_event({"event": "gridboards_changed", "board_id": board_id, "counts": manager.counts()})
    log_state_change(
        board_id=board_id,
        event_id=board.event_id,
        venue=board.venue,
        prev_mode=old_mode, prev_config=old.current_config,
        new_mode=board.current_mode, new_config=board.current_config,
        operation="configure", source="admin", scheduled_time=body.start_time,
    )
    return state
