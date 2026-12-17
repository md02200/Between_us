import asyncio
import functools
import os
from pathlib import Path

import socketio
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ratelimit import RateLimiter
from rooms import (
    ANSWER_SECONDS,
    RECONNECT_GRACE_SECONDS,
    SCORING_SECONDS,
    RoomManager,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# The frontend is served by this same app, so by default only same-origin
# websocket connections are accepted. To allow another site, set
# ALLOWED_ORIGINS="https://example.com,https://other.com" (or "*" for anyone).
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
SOCKET_CORS = "*" if ALLOWED_ORIGINS == ["*"] else (ALLOWED_ORIGINS or None)

sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins=SOCKET_CORS,
    ping_interval=10,
    ping_timeout=25,
)
app = FastAPI(title="Between Us")
if ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

manager = RoomManager()
limiter = RateLimiter(max_events=40, window=10.0)


@app.middleware("http")
async def no_cache_frontend(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/js/") or path.startswith("/css/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


def game_event(fn):
    """Register a socket event handler behind the per-connection rate limiter."""

    @functools.wraps(fn)
    async def wrapper(sid, *args):
        if not limiter.allow(sid):
            await sio.emit("error", {"code": "rate_limited"}, to=sid)
            return None
        return await fn(sid, *args)

    sio.on(fn.__name__, wrapper)
    return wrapper


async def fail(sid, exc: ValueError) -> None:
    await sio.emit("error", {"code": str(exc)}, to=sid)


def ensure_scoring_timer(room) -> None:
    """Whatever moved the room into 'scoring', make sure exactly one pause timer runs."""
    if room.phase == "scoring" and (room.scoring_task is None or room.scoring_task.done()):
        room.scoring_task = asyncio.create_task(run_scoring_pause(room.id))


async def emit_state(room, extra: dict | None = None) -> None:
    if room is None or room.id not in manager.rooms:
        return
    ensure_scoring_timer(room)
    payload_extra = extra or {}
    for player in room.players:
        if player.sid and player.connected:
            data = room.public_state(player.id)
            data.update(payload_extra)
            await sio.emit("state", data, to=player.sid)


async def send_joined(sid, room, player, **extra) -> None:
    await sio.enter_room(sid, room.id)
    await sio.emit(
        "joined",
        {
            "player": player.public(),
            "session_token": player.session_token,
            "is_host": player.id == room.host_id,
            **extra,
        },
        to=sid,
    )


async def schedule_expire(room_id: str, player_id: str) -> None:
    await asyncio.sleep(RECONNECT_GRACE_SECONDS + 0.5)
    result = await manager.expire_if_needed(room_id, player_id)
    if result:
        room, player = result
        await emit_state(room, {"notice": "player_left", "notice_name": player.name})


async def run_answer_timer(room_id: str) -> None:
    await asyncio.sleep(ANSWER_SECONDS)
    room = await manager.close_answering(room_id)
    if room:
        await emit_state(room, {"notice": "time_up"})


async def run_scoring_pause(room_id: str) -> None:
    await asyncio.sleep(SCORING_SECONDS)
    room = await manager.advance_after_scoring(room_id)
    if room:
        await emit_state(room)


@sio.event
async def connect(sid, environ, auth):
    await sio.emit("connected", {"sid": sid}, to=sid)


@sio.event
async def disconnect(sid):
    limiter.forget(sid)
    result = await manager.mark_disconnect(sid)
    if not result:
        return
    room, player = result
    await emit_state(room, {"notice": "player_away", "notice_name": player.name})
    asyncio.create_task(schedule_expire(room.id, player.id))


@game_event
async def ping_alive(sid, data=None):
    room = await manager.heartbeat(sid)
    if room:
        await sio.emit("pong_alive", {"ok": True}, to=sid)


@game_event
async def create_room(sid, data=None):
    try:
        room, player = await manager.create_room((data or {}).get("name", ""), sid)
    except ValueError as exc:
        return await fail(sid, exc)
    await send_joined(sid, room, player)
    await emit_state(room)


@game_event
async def join_room(sid, data=None):
    data = data or {}
    try:
        room, player = await manager.join_room(data.get("room_id", ""), data.get("name", ""), sid)
    except ValueError as exc:
        return await fail(sid, exc)
    await send_joined(sid, room, player)
    await emit_state(room)


@game_event
async def reconnect_session(sid, data=None):
    try:
        room, player = await manager.reconnect((data or {}).get("session_token", ""), sid)
    except ValueError as exc:
        return await fail(sid, exc)
    await send_joined(sid, room, player, reconnected=True)
    await emit_state(room, {"notice": "player_back", "notice_name": player.name})


@game_event
async def set_rounds(sid, data=None):
    try:
        room = await manager.set_rounds(sid, (data or {}).get("rounds"))
    except ValueError as exc:
        return await fail(sid, exc)
    await emit_state(room)


@game_event
async def start_game(sid, data=None):
    try:
        room = await manager.start_game(sid)
    except ValueError as exc:
        return await fail(sid, exc)
    await emit_state(room)


@game_event
async def submit_question(sid, data=None):
    try:
        room = await manager.submit_question(sid, (data or {}).get("text", ""))
    except ValueError as exc:
        return await fail(sid, exc)
    if room.phase == "answering":
        manager._cancel_timer(room)
        room.timer_task = asyncio.create_task(run_answer_timer(room.id))
    await emit_state(room)


@game_event
async def submit_answer(sid, data=None):
    try:
        room, done = await manager.submit_answer(sid, (data or {}).get("text", ""))
    except ValueError as exc:
        return await fail(sid, exc)
    await emit_state(room)


@game_event
async def rate_answer(sid, data=None):
    data = data or {}
    try:
        room, finished = await manager.rate_answer(sid, data.get("player_id", ""), data.get("rating", ""))
    except ValueError as exc:
        return await fail(sid, exc)
    await emit_state(room, {"notice": "scored"} if finished else None)


@game_event
async def end_game(sid, data=None):
    try:
        room = await manager.end_game(sid)
    except ValueError as exc:
        return await fail(sid, exc)
    await emit_state(room)


@game_event
async def play_again(sid, data=None):
    try:
        room = await manager.play_again(sid)
    except ValueError as exc:
        return await fail(sid, exc)
    await emit_state(room)


@game_event
async def leave_room(sid, data=None):
    result = await manager.leave(sid)
    if result:
        room, player = result
        await sio.leave_room(sid, room.id)
    await sio.emit("left", {"ok": True}, to=sid)
    if result:
        await emit_state(room, {"notice": "player_left", "notice_name": player.name})


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.get("/")
async def index():
    return FileResponse(
        FRONTEND_DIR / "index.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(FRONTEND_DIR / "assets" / "favicon.svg", media_type="image/svg+xml")


if FRONTEND_DIR.exists():
    app.mount("/css", StaticFiles(directory=FRONTEND_DIR / "css"), name="css")
    app.mount("/js", StaticFiles(directory=FRONTEND_DIR / "js"), name="js")
    assets_dir = FRONTEND_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")


socket_app = socketio.ASGIApp(sio, other_asgi_app=app, socketio_path="socket.io")


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("main:socket_app", host="0.0.0.0", port=port, reload=False)
