"""HTTP control panel for one ESP32. Run: python -m uvicorn main:app."""

import asyncio
import json
import os
import secrets
import sqlite3
import time
import threading
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from guide import render_guide

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("ESP_DATABASE", str(ROOT / "data.sqlite3")))

# SQL writes run in FastAPI worker threads, sockets live in the asyncio loop.
_subscribers = set()
_subscribers_lock = threading.Lock()


def notify_commands():
    with _subscribers_lock:
        subscribers = tuple(_subscribers)
    for loop, changed in subscribers:
        try:
            loop.call_soon_threadsafe(changed.set)
        except RuntimeError:  # A disconnected client's loop may have closed.
            pass

COLORS = {
    "white": {"label": "Белый", "rgb": [255, 255, 255]},
    "pink": {"label": "Розовый", "rgb": [255, 0, 51]},
    "red": {"label": "Красный", "rgb": [255, 0, 0]},
    "orange": {"label": "Оранжевый", "rgb": [255, 51, 0]},
    "yellow": {"label": "Жёлтый", "rgb": [255, 180, 0]},
    "green": {"label": "Зелёный", "rgb": [0, 255, 0]},
    "cyan": {"label": "Голубой", "rgb": [0, 200, 255]},
    "blue": {"label": "Синий", "rgb": [0, 0, 255]},
    "violet": {"label": "Фиолетовый", "rgb": [162, 0, 230]},
    "off": {"label": "Выключить", "rgb": [0, 0, 0]},
}
DIFFICULTIES = {
    "easy": {"label": "Лёгкий", "color": "green", "rgb": [0, 255, 0]},
    "medium": {"label": "Средний", "color": "yellow", "rgb": COLORS["yellow"]["rgb"]},
    "hard": {"label": "Сложный", "color": "red", "rgb": [255, 0, 0]},
}
PRESETS = [
    {"name": "Короткий сигнал", "duration_seconds": 0.2, "frequency_hz": 300},
    {"name": "Подтверждение", "duration_seconds": 0.5, "frequency_hz": 500},
    {"name": "Тревога", "duration_seconds": 2, "frequency_hz": 700},
]
MELODIES = {
    "victory": {
        "name": "Победа",
        "notes": [
            {"frequency_hz": 523, "duration_seconds": 0.15, "pause_seconds": 0.04},
            {"frequency_hz": 659, "duration_seconds": 0.15, "pause_seconds": 0.04},
            {"frequency_hz": 784, "duration_seconds": 0.15, "pause_seconds": 0.04},
            {"frequency_hz": 1047, "duration_seconds": 0.45, "pause_seconds": 0},
        ],
    },
    "defeat": {
        "name": "Поражение",
        "notes": [
            {"frequency_hz": 392, "duration_seconds": 0.25, "pause_seconds": 0.06},
            {"frequency_hz": 330, "duration_seconds": 0.25, "pause_seconds": 0.06},
            {"frequency_hz": 262, "duration_seconds": 0.25, "pause_seconds": 0.06},
            {"frequency_hz": 196, "duration_seconds": 0.65, "pause_seconds": 0},
        ],
    },
    "victory_epic": {
        "name": "Победа — фанфары",
        "notes": [
            {"frequency_hz": 523, "duration_seconds": 0.09, "pause_seconds": 0.02},
            {"frequency_hz": 659, "duration_seconds": 0.09, "pause_seconds": 0.02},
            {"frequency_hz": 784, "duration_seconds": 0.09, "pause_seconds": 0.02},
            {"frequency_hz": 1047, "duration_seconds": 0.18, "pause_seconds": 0.04},
            {"frequency_hz": 1319, "duration_seconds": 0.18, "pause_seconds": 0.04},
            {"frequency_hz": 1568, "duration_seconds": 0.14, "pause_seconds": 0.12},
            {"frequency_hz": 1568, "duration_seconds": 0.65, "pause_seconds": 0},
        ],
    },
    "defeat_epic": {
        "name": "Поражение — провал",
        "notes": [
            {"frequency_hz": 880, "duration_seconds": 0.12, "pause_seconds": 0.03},
            {"frequency_hz": 440, "duration_seconds": 0.12, "pause_seconds": 0.03},
            {"frequency_hz": 880, "duration_seconds": 0.12, "pause_seconds": 0.03},
            {"frequency_hz": 440, "duration_seconds": 0.18, "pause_seconds": 0.06},
            {"frequency_hz": 330, "duration_seconds": 0.22, "pause_seconds": 0.04},
            {"frequency_hz": 220, "duration_seconds": 0.28, "pause_seconds": 0.04},
            {"frequency_hz": 110, "duration_seconds": 0.85, "pause_seconds": 0},
        ],
    },
}


def melody(name, *score):
    """Score entries are (frequency in Hz, tone in ms, pause in ms)."""
    return {"name": name, "notes": [
        {"frequency_hz": hz, "duration_seconds": tone / 1000, "pause_seconds": pause / 1000}
        for hz, tone, pause in score
    ]}


MELODIES.update({
    "victory_arcade": melody("Победа — аркада",
        (660, 80, 30), (990, 80, 30), (1320, 130, 70), (990, 80, 20), (1580, 260, 0)),
    "victory_march": melody("Победа — марш",
        (392, 150, 45), (392, 75, 35), (523, 220, 50), (659, 140, 40), (784, 420, 0)),
    "victory_bells": melody("Победа — колокольчики",
        (1047, 180, 90), (1319, 130, 60), (1175, 180, 90), (1568, 320, 100), (2093, 240, 0)),
    "defeat_glitch": melody("Поражение — сбой",
        (740, 65, 20), (247, 85, 15), (698, 55, 80), (185, 90, 20), (523, 60, 35), (147, 300, 0)),
    "defeat_echo": melody("Поражение — эхо",
        (466, 200, 80), (311, 300, 160), (311, 140, 220), (311, 75, 0)),
    "defeat_march": melody("Поражение — отбой",
        (349, 280, 80), (349, 100, 40), (330, 200, 60), (262, 240, 80), (175, 500, 0)),
    "explosion": melody("Взрыв",
        (1850, 50, 0), (330, 60, 0), (580, 50, 0), (205, 80, 0),
        (155, 110, 0), (118, 150, 10), (82, 220, 0)),
})


@contextmanager
def database():
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        # Keep command writes ordered, including across workers.
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
        if connection.total_changes:
            notify_commands()  # Only committed commands may be pushed.
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL, payload TEXT NOT NULL, created_at REAL NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS games (
            id TEXT PRIMARY KEY, command_id INTEGER NOT NULL,
            level TEXT NOT NULL, duration_seconds INTEGER NOT NULL,
            status TEXT NOT NULL, created_at REAL NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS game_results (
            game_id TEXT PRIMARY KEY, solved_mask INTEGER, elapsed_ms INTEGER)""")
    yield


app = FastAPI(title="ESP32 Control API", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class BuzzerInput(Input):
    duration_seconds: float = Field(ge=0.05, le=60)
    frequency_hz: int = Field(ge=20, le=20000, strict=True)


class TimerInput(Input):
    duration_seconds: int = Field(ge=1, le=86400, strict=True)


class TimerAdjustInput(Input):
    delta_seconds: int = Field(strict=True)

    @field_validator("delta_seconds")
    @classmethod
    def check_delta(cls, value: int) -> int:
        if value not in (-10, 10):
            raise ValueError("Допустимо только -10 или 10 секунд")
        return value


class DifficultyInput(Input):
    level: Literal["easy", "medium", "hard"]


class GameInput(TimerInput, DifficultyInput):
    pass


class GameEvent(Input):
    game_id: str = Field(min_length=1, max_length=64)
    event: Literal["ready", "started", "won", "lost"]
    solved_mask: int | None = Field(default=None, ge=0, le=7, strict=True)
    elapsed_ms: int | None = Field(default=None, ge=0, le=4294967295, strict=True)


class ColorInput(Input):
    color: Literal["white", "pink", "red", "orange", "yellow", "green", "cyan", "blue", "violet", "off"]


def add_command(db, kind, payload):
    cursor = db.execute(
        "INSERT INTO commands (type, payload, created_at) VALUES (?, ?, ?)",
        (kind, json.dumps(payload), time.time()),
    )
    return cursor.lastrowid


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/play", include_in_schema=False)
def play_page():
    return FileResponse(ROOT / "static" / "play.html")


@app.post("/api/game/prepare")
def prepare_game(body: GameInput):
    game_id = secrets.token_hex(16)
    with database() as db:
        db.execute("UPDATE games SET status = 'superseded' WHERE status IN ('pending', 'ready')")
        command_id = add_command(db, "game.prepare", {
            "game_id": game_id, "seed": secrets.randbelow(10000),
            "level": body.level, "duration_seconds": body.duration_seconds,
        })
        db.execute("INSERT INTO games VALUES (?, ?, ?, ?, 'pending', ?)",
                   (game_id, command_id, body.level, body.duration_seconds, time.time()))
    return {"game_id": game_id, "command_id": command_id, "status": "pending", **body.model_dump()}


@app.get("/api/esp32/connection")
def esp_connection():
    with _subscribers_lock:
        return {"connected": bool(_subscribers)}

@app.get("/api/game/current")
def current_game():
    with database() as db:
        row = db.execute("SELECT * FROM games ORDER BY rowid DESC LIMIT 1").fetchone()
    return dict(row) if row else None


@app.post("/api/game/{game_id}/resend")
def resend_game(game_id: str):
    with database() as db:
        row = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Игра не найдена")
        if row["status"] != "pending":
            raise HTTPException(409, "Повторная отправка доступна только до подтверждения ESP")
        original = db.execute("SELECT payload FROM commands WHERE id = ?", (row["command_id"],)).fetchone()
        command_id = add_command(db, "game.prepare", json.loads(original["payload"]))
        db.execute("UPDATE games SET command_id = ? WHERE id = ?", (command_id, game_id))
    return {"game_id": game_id, "command_id": command_id, "status": "pending"}


@app.get("/api/game/{game_id}")
def game_status(game_id: str):
    with database() as db:
        row = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Игра не найдена")
    return dict(row)


@app.post("/api/esp32/game/events")
def game_event(body: GameEvent):
    with database() as db:
        row = db.execute("SELECT * FROM games WHERE id = ?", (body.game_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Игра не найдена")
        # Events are repeatable after reconnect, but cannot reverse or skip stages.
        status = row["status"]
        target = body.event
        allowed = {"pending": {"ready"}, "ready": {"started"}, "started": {"won", "lost"}}
        if target in allowed.get(status, set()):
            db.execute("UPDATE games SET status = ? WHERE id = ?", (target, body.game_id))
            status = target
        elif status == "superseded" or (target != status and not (
            target == "ready" and status in {"started", "won", "lost"} or
            target == "started" and status in {"won", "lost"}
        )):
            raise HTTPException(409, "Недопустимый этап игры")
        if target == status and target in {"won", "lost"}:
            db.execute("""INSERT INTO game_results VALUES (?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                solved_mask = coalesce(game_results.solved_mask, excluded.solved_mask),
                elapsed_ms = coalesce(game_results.elapsed_ms, excluded.elapsed_ms)""",
                (body.game_id, body.solved_mask, body.elapsed_ms))
    return {"game_id": body.game_id, "status": status}


@app.get("/history", include_in_schema=False)
def history_page():
    return FileResponse(ROOT / "static" / "history.html")


@app.get("/api/history")
def game_history():
    with database() as db:
        rows = db.execute("""SELECT g.id, g.created_at, g.level, g.duration_seconds, g.status,
            r.solved_mask, r.elapsed_ms FROM games g
            LEFT JOIN game_results r ON r.game_id = g.id
            WHERE g.status IN ('won','lost') ORDER BY g.rowid DESC""")
        return [dict(row) for row in rows]


@app.get("/guide", response_class=HTMLResponse, include_in_schema=False)
def game_guide():
    try:
        return render_guide()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Руководство не найдено") from exc


@app.get("/api/buzzer/presets")
def buzzer_presets():
    return PRESETS


@app.post("/api/seed/generate")
def generate_seed():
    seed = secrets.randbelow(10000)
    with database() as db:
        command_id = add_command(db, "seed.set", {"seed": seed})
        return {"command_id": command_id}


@app.post("/api/wires/generate")
def generate_wires(body: DifficultyInput):
    seed = secrets.randbelow(10000)
    with database() as db:
        command_id = add_command(db, "wires.generate", {"seed": seed, "level": body.level})
        return {"command_id": command_id}


@app.get("/api/buzzer/melodies")
def buzzer_melodies():
    return [{"id": key, **value} for key, value in MELODIES.items()]


@app.post("/api/buzzer/melodies/{melody_id}/play")
def play_melody(melody_id: str):
    if melody_id not in MELODIES:
        raise HTTPException(status_code=404, detail="Неизвестная мелодия")
    with database() as db:
        command_id = add_command(db, "buzzer.sequence", {
            "preset": melody_id, "notes": MELODIES[melody_id]["notes"],
        })
        return {"command_id": command_id}


@app.get("/api/colors")
def colors():
    return [{"color": key, **value} for key, value in COLORS.items()]


@app.put("/api/color")
def set_color(body: ColorInput):
    with database() as db:
        command_id = add_command(db, "color.set", {"color": body.color, **COLORS[body.color]})
        return {"command_id": command_id}


@app.post("/api/buzzer/play")
def play_buzzer(body: BuzzerInput):
    with database() as db:
        command_id = add_command(db, "buzzer.play", body.model_dump())
        return {"command_id": command_id}


@app.put("/api/difficulty")
def set_difficulty(body: DifficultyInput):
    with database() as db:
        command_id = add_command(db, "difficulty.set", {"level": body.level, **DIFFICULTIES[body.level]})
        return {"command_id": command_id}


@app.put("/api/timer")
def set_timer(body: TimerInput):
    with database() as db:
        command_id = add_command(db, "timer.set", body.model_dump())
        return {"command_id": command_id}


@app.post("/api/timer/start")
def start_timer():
    with database() as db:
        command_id = add_command(db, "timer.start", {})
        return {"command_id": command_id}


@app.post("/api/timer/adjust")
def adjust_timer(body: TimerAdjustInput):
    with database() as db:
        command_id = add_command(db, "timer.adjust", body.model_dump())
        return {"command_id": command_id}


@app.post("/api/timer/stop")
def stop_timer():
    with database() as db:
        command_id = add_command(db, "timer.stop", {})
        return {"command_id": command_id}


@app.get("/api/esp32/commands")
def get_commands(after_id: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
    """Non-destructive polling. ESP32 stores the last processed ID and sends it as after_id."""
    with database() as db:
        rows = db.execute(
            "SELECT * FROM commands WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)
        ).fetchall()
        commands = [
            {"id": row["id"], "type": row["type"], "payload": json.loads(row["payload"]),
             "created_at": row["created_at"]}
            for row in rows
        ]
        return {
            "commands": commands,
            "next_after_id": commands[-1]["id"] if commands else after_id,
        }


async def wait_for_command_or_disconnect(websocket, changed):
    ready = asyncio.create_task(changed.wait())
    disconnected = asyncio.create_task(websocket.receive_json())
    tasks = {ready, disconnected}
    try:
        done, _ = await asyncio.wait(tasks, timeout=10, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            await disconnected  # Raises WebSocketDisconnect if the client closed.
            raise ValueError("Unexpected message while idle")
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@app.websocket("/api/esp32/commands/ws")
async def command_stream(websocket: WebSocket):
    """Push after commit; reconnect resumes with the device's accepted command ID."""
    await websocket.accept()
    subscriber = (asyncio.get_running_loop(), asyncio.Event())
    loop, changed = subscriber
    try:
        hello = await asyncio.wait_for(websocket.receive_json(), timeout=15)
        cursor = hello.get("after_id") if isinstance(hello, dict) else None
        if type(cursor) is not int or not 0 <= cursor <= 9223372036854775807:
            await websocket.close(code=1008)
            return
        with _subscribers_lock:
            _subscribers.add(subscriber)
        while True:
            changed.clear()
            # Read before waiting: a command committed during connect cannot be lost.
            batch = await asyncio.to_thread(get_commands, cursor, 4)
            await websocket.send_json(batch)
            ack = await asyncio.wait_for(websocket.receive_json(), timeout=15)
            ack_id = ack.get("after_id") if isinstance(ack, dict) else None
            if type(ack_id) is not int or ack_id != batch["next_after_id"]:
                await websocket.close(code=1008)
                return
            cursor = ack_id
            if len(batch["commands"]) == 4:
                continue  # Drain backlog without waiting for a new write.
            # Empty batches every ten seconds keep the idle channel alive.
            await wait_for_command_or_disconnect(websocket, changed)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except (asyncio.TimeoutError, ValueError):
        await websocket.close(code=1008)
    finally:
        with _subscribers_lock:
            _subscribers.discard(subscriber)
