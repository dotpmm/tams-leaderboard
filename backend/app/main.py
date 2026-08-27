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
from .config import ADMIN_PASSWORD, ADMIN_USERNAME, EVENT_COUNT, NODE_ID, SESSION_HTTPS_ONLY, SESSION_SECRET, VALID_ROOMS
from .events_config import get_event_metadata
from .db import (
    AsyncSessionLocal,
    get_db,
    init_db,
)
from .pubsub import cache, close_redis, init_redis, publish_gridboard_update, publish_settings_update, publish_update, redis_listener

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


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocket]] = {r: set() for r in VALID_ROOMS}
        self._gridboards: dict[str, set[WebSocket]] = {}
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
            "total": sum(len(conns) for conns in self._rooms.values()) + sum(len(conns) for conns in self._gridboards.values()),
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


@app.get("/")
async def serve_ui():
    return FileResponse(FRONTEND)


@app.get("/gridboard")
async def serve_gridboard():
    return FileResponse(GRIDBOARD_FRONTEND)


@app.get("/login")
async def serve_login():
    return FileResponse(LOGIN_FRONTEND)


@app.get("/moderator")
async def serve_moderator(user=Depends(current_user)):
    if user.role != "moderator":
        raise HTTPException(status_code=403, detail="Moderator access required")
    return FileResponse(MOD_FRONTEND)

@app.get("/admin")
async def serve_admin(_=Depends(require_admin)):
    return FileResponse(ADMIN_FRONTEND)


@app.get("/api/events")
async def events():
    return [get_event_metadata(i) for i in range(1, EVENT_COUNT + 1)]


@app.get("/api/settings")
async def get_settings(db: AsyncSession = Depends(get_db)):
    return await current_settings(db)


@app.put("/admin/settings")
async def update_settings(body: schemas.SettingsUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    require_same_origin(request)
    await crud.set_setting(db, HEADER_TEXT_KEY, body.header_text.strip())
    settings = await current_settings(db)
    await publish_settings_update(settings)
    return settings


@app.get("/connections")
async def connections(_=Depends(require_admin)):
    return manager.counts()


@app.post("/login")
async def login(body: schemas.LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    require_same_origin(request)
    rate_key = f"{body.username.lower()}|{request.client.host if request.client else '?'}"
    if not _check_login_rate(rate_key):
        logger.warning("Rate limited login: user=%s ip=%s", body.username, request.client.host if request.client else "?")
        raise HTTPException(status_code=429, detail="Too many attempts. Try again shortly.")
    user = await crud.get_user_by_username(db, body.username)
    if user is None or not user.active or not crud.verify_password(body.password, user.password_hash):
        _record_failed_login(rate_key)
        logger.warning("Failed login: user=%s ip=%s", body.username, request.client.host if request.client else "?")
        raise HTTPException(status_code=401, detail="Invalid username or password")
    _login_attempts.pop(rate_key, None)
    request.session.clear()
    request.session["user_id"] = user.id
    logger.info("Login success: user=%s role=%s ip=%s", user.username, user.role, request.client.host if request.client else "?")
    return user_summary(user)


@app.post("/auth/logout")
async def logout(request: Request):
    require_same_origin(request)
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
            "moderator_username": log.moderator_username,
            "action": log.action,
            "event_id": log.event_id,
            "target_username": log.target_username,
            "old_value": log.old_value,
            "new_value": log.new_value,
        }
        for log in logs
    ]


@app.post("/admin/moderators")
async def create_moderator(body: schemas.ModeratorCreateRequest, request: Request, db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    require_same_origin(request)
    try:
        return user_summary(await crud.create_moderator(db, body.username, body.password, body.event_id))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.patch("/admin/moderators/{moderator_id}")
async def change_moderator(moderator_id: int, body: schemas.ModeratorUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    require_same_origin(request)
    user = await crud.get_user(db, moderator_id)
    if user is None or user.role != "moderator":
        raise HTTPException(status_code=404, detail="Moderator not found")
    user = await crud.update_moderator(db, user, password=body.password, active=body.active)
    return user_summary(user) | {"active": user.active}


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
    return [{
        "id": board.id,
        "display_name": board.display_name or f"Gridboard {board.id}",
        "mode": board.current_mode,
        "config": board.current_config,
        "last_seen": board.last_seen,
        "connected": board.id in connected,
    } for board in boards]


@app.post("/api/gridboard/connect")
async def connect_gridboard(body: schemas.GridboardConnectRequest, db: AsyncSession = Depends(get_db)):
    board = await crud.create_gridboard_connection(db, body.display_name)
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
async def disconnect_gridboard(board_id: int, db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    board = await crud.disconnect_gridboard(db, board_id)
    if board is None:
        raise HTTPException(status_code=404, detail="Gridboard not found")
    await manager.disconnect_gridboard_all(str(board_id))
    logger.info("Gridboard disconnected: id=%d name=%s", board_id, board.display_name)
    return {"status": "ok"}


@app.put("/admin/gridboards/bulk")
async def bulk_configure_gridboards(body: schemas.GridboardUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    require_same_origin(request)
    config = body.model_dump(exclude={"mode"}, exclude_none=True)
    results = []
    for board in await crud.list_gridboards(db):
        board = await crud.update_gridboard(db, board.id, body.mode, config)
        state = {"id": board.id, "mode": board.current_mode, "config": board.current_config}
        await publish_gridboard_update(board.id, state)
        results.append(state)
    return results


@app.put("/admin/gridboards/{board_id}")
async def configure_gridboard(board_id: int, body: schemas.GridboardUpdateRequest, request: Request, db: AsyncSession = Depends(get_db), _=Depends(require_admin)):
    require_same_origin(request)
    board = await crud.update_gridboard(db, board_id, body.mode, body.model_dump(exclude={"mode"}, exclude_none=True))
    state = {"id": board.id, "mode": board.current_mode, "config": board.current_config}
    await publish_gridboard_update(board_id, state)
    return state
