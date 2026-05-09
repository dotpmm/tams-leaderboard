import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .config import NODE_ID
from .db import (
    AsyncSessionLocal,
    fetch_event_leaderboard,
    get_db,
    init_db,
    upsert_score,
)
from .pubsub import cache, close_redis, init_redis, publish_update, redis_listener

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

VALID_ROOMS = [str(i) for i in range(1, 11)] + ["gridboard"]
# ^^^ /ws subscribers list

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
FRONTEND = os.path.join(FRONTEND_DIR, "index.html")
GRIDBOARD_FRONTEND = os.path.join(FRONTEND_DIR, "gridboard.html")
MOD_FRONTEND = os.path.join(FRONTEND_DIR, "moderator.html")


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocket]] = {r: set() for r in VALID_ROOMS}

    async def connect(self, room: str, ws: WebSocket) -> None:
        await ws.accept()
        self._rooms[room].add(ws)

    def disconnect(self, room: str, ws: WebSocket) -> None:
        self._rooms[room].discard(ws)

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
        return {r: len(conns) for r, conns in self._rooms.items() if conns}


manager = ConnectionManager()

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting TAMS Leaderboard - node: %s", NODE_ID)
    await init_db()
    async with AsyncSessionLocal() as db:
        for i in range(1, 11):
            cache.set(str(i), await fetch_event_leaderboard(db, i))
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


app = FastAPI(title="TAMS Leaderboard", version="2.1.0", lifespan=lifespan)


@app.get("/")
async def serve_ui():
    return FileResponse(FRONTEND)


@app.get("/gridboard")
async def serve_gridboard():
    return FileResponse(GRIDBOARD_FRONTEND)


@app.get("/moderator")
async def serve_moderator():
    return FileResponse(MOD_FRONTEND)

@app.get("/connections")
async def connections():
    return manager.counts()


@app.websocket("/ws/{room}")
async def ws_endpoint(room: str, websocket: WebSocket):
    if room not in VALID_ROOMS:
        await websocket.close(code=4004)
        return
    await manager.connect(room, websocket)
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


class UpdateRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    event_id: int = Field(..., ge=1, le=10)
    score: int = Field(..., ge=0)


@app.post("/moderator/update")
async def moderator_update(body: UpdateRequest, db: AsyncSession = Depends(get_db)):
    try:
        await upsert_score(db, body.username, body.event_id, body.score)
        event_data = await fetch_event_leaderboard(db, body.event_id)
        payload = json.dumps({
            "event_id": body.event_id,
            "event_data": event_data,
        })
        await publish_update(payload)
        logger.info("Updated %s event=%d score=%d", body.username, body.event_id, body.score)
        return {"status": "ok", "username": body.username, "event_id": body.event_id, "score": body.score}
    except Exception as exc:
        logger.error("Update failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc))
