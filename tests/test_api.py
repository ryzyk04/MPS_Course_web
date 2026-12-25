import json
import tempfile
from unittest.mock import patch
import unittest
import time
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import main


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.old_database = main.DATABASE
        main.DATABASE = Path(self.directory.name) / "test.sqlite3"
        self.client = TestClient(main.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        main.DATABASE = self.old_database
        self.directory.cleanup()

    def test_page_and_assets(self):
        for path in ("/", "/play", "/static/play.js", "/static/play.css", "/static/app.js", "/static/style.css", "/static/guide.css", "/docs", "/openapi.json"):
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_game_preparation_waits_for_explicit_device_events(self):
        self.assertIsNone(self.client.get("/api/game/current").json())
        with self.client.websocket_connect("/api/esp32/commands/ws") as socket:
            socket.send_json({"after_id": 0})
            empty = socket.receive_json()
            socket.send_json({"after_id": empty["next_after_id"]})
            result = self.client.post("/api/game/prepare", json={
                "level": "hard", "duration_seconds": 305,
            }).json()
            game_id = result["game_id"]
            command = socket.receive_json()["commands"][0]
            self.assertEqual(command["type"], "game.prepare")
            self.assertEqual(command["payload"]["game_id"], game_id)
            self.assertEqual(command["payload"]["level"], "hard")
            self.assertEqual(command["payload"]["duration_seconds"], 305)
            self.assertTrue(0 <= command["payload"]["seed"] <= 9999)
            socket.send_json({"after_id": command["id"]})
            self.assertEqual(self.client.get(f"/api/game/{game_id}").json()["status"], "pending")
        endpoint = "/api/esp32/game/events"
        def event(value):
            return self.client.post(endpoint, json={"game_id": game_id, "event": value})
        self.assertEqual(event("started").status_code, 409)
        self.assertEqual(event("ready").json()["status"], "ready")
        self.assertEqual(event("ready").json()["status"], "ready")
        self.assertEqual(event("started").json()["status"], "started")
        self.assertEqual(event("ready").json()["status"], "started")
        self.assertEqual(event("started").json()["status"], "started")
        self.assertEqual(self.client.get("/api/game/current").json()["status"], "started")

    def test_game_validation_and_stale_events(self):
        payload = {"level": "easy", "duration_seconds": 60}
        old = self.client.post("/api/game/prepare", json=payload).json()["game_id"]
        new = self.client.post("/api/game/prepare", json=payload).json()["game_id"]
        self.assertEqual(self.client.post("/api/esp32/game/events", json={
            "game_id": old, "event": "ready",
        }).status_code, 409)
        self.assertEqual(self.client.get(f"/api/game/{old}").json()["status"], "superseded")
        self.assertEqual(self.client.get("/api/game/current").json()["id"], new)
        for seconds in (0, 86401, 1.5):
            self.assertEqual(self.client.post("/api/game/prepare", json={
                **payload, "duration_seconds": seconds,
            }).status_code, 422)
        self.assertEqual(self.client.get("/api/game/missing").status_code, 404)

    def test_finished_games_history(self):
        for outcome in ("won", "lost"):
            game = self.client.post("/api/game/prepare", json={"level": "hard", "duration_seconds": 240}).json()
            for event in ("ready", "started", outcome, outcome):
                payload = {"game_id": game["game_id"], "event": event}
                if event == "won":
                    payload.update(solved_mask=6, elapsed_ms=35251)
                self.assertEqual(self.client.post("/api/esp32/game/events", json=payload).status_code, 200)
        loss, win = self.client.get("/api/history").json()
        self.assertIsNone(loss["solved_mask"])  # Legacy firmware.
        self.assertEqual((win["status"], win["solved_mask"], win["elapsed_ms"],
                          win["level"], win["duration_seconds"]), ("won", 6, 35251, "hard", 240))

    def test_resend_preserves_all_settings_and_game_id(self):
        created = self.client.post("/api/game/prepare", json={
            "level": "medium", "duration_seconds": 360,
        }).json()
        original = self.client.get("/api/esp32/commands").json()["commands"][0]
        result = self.client.post(f'/api/game/{created["game_id"]}/resend').json()
        retried = self.client.get("/api/esp32/commands").json()["commands"][-1]
        self.assertGreater(result["command_id"], created["command_id"])
        self.assertEqual(retried["payload"], original["payload"])
        self.assertEqual(self.client.get("/api/game/current").json()["status"], "pending")
        self.client.post("/api/esp32/game/events", json={
            "game_id": created["game_id"], "event": "ready",
        })
        self.assertEqual(self.client.post(f'/api/game/{created["game_id"]}/resend').status_code, 409)

    def test_player_guide_renders_rules_and_diagrams(self):
        self.assertIn('href="/guide"', self.client.get("/").text)
        response = self.client.get("/guide")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        for section in ("провода", "саймон", "лабиринт"):
            self.assertIn(f'href="#{section}"', response.text)
            self.assertIn(f'id="{section}"', response.text)
        self.assertIn("<table>", response.text)
        self.assertIn('<img src="data:image/png;base64,', response.text)

    def test_command_order_and_polling(self):
        actions = [
            ("PUT", "/api/timer", {"duration_seconds": 120}),
            ("POST", "/api/timer/start", None),
            ("POST", "/api/timer/stop", None),
            ("PUT", "/api/difficulty", {"level": "medium"}),
            ("POST", "/api/buzzer/play", {"duration_seconds": 0.2, "frequency_hz": 2000}),
        ]
        for method, path, body in actions:
            self.assertEqual(self.client.request(method, path, json=body).status_code, 200)
        first = self.client.get("/api/esp32/commands?limit=2").json()
        self.assertEqual([c["type"] for c in first["commands"]], ["timer.set", "timer.start"])
        self.assertEqual(first["commands"][0]["payload"], {"duration_seconds": 120})
        self.assertEqual(first["commands"][1]["payload"], {})
        cursor = first["next_after_id"]
        remaining = self.client.get(f"/api/esp32/commands?after_id={cursor}").json()
        self.assertEqual([c["type"] for c in remaining["commands"]], ["timer.stop", "difficulty.set", "buzzer.play"])
        self.assertEqual(remaining["commands"][1]["payload"]["rgb"], [255, 180, 0])
        self.assertEqual(self.client.get(f"/api/esp32/commands?after_id={cursor}").json()["commands"], remaining["commands"])
        end = remaining["next_after_id"]
        self.assertEqual(self.client.get(f"/api/esp32/commands?after_id={end}").json()["commands"], [])

    def test_start_is_only_a_command_without_server_timer(self):
        response = self.client.post("/api/timer/start")
        self.assertEqual(response.json(), {"command_id": 1})
        commands = self.client.get("/api/esp32/commands").json()
        self.assertNotIn("state", commands)
        self.assertEqual(commands["commands"][0]["payload"], {})
        self.assertEqual(self.client.get("/api/state").status_code, 404)

    def test_validation_does_not_add_commands(self):
        for path, body in [
            ("/api/timer", {"duration_seconds": 0}),
            ("/api/timer", {"duration_seconds": 1.5}),
            ("/api/difficulty", {"level": "unknown"}),
        ]:
            self.assertEqual(self.client.put(path, json=body).status_code, 422)
        for body in [
            {"duration_seconds": -1, "frequency_hz": 1000},
            {"duration_seconds": 1, "frequency_hz": 20001},
            {"duration_seconds": 1, "frequency_hz": True},
        ]:
            self.assertEqual(self.client.post("/api/buzzer/play", json=body).status_code, 422)
        self.assertEqual(self.client.get("/api/esp32/commands?after_id=-1").status_code, 422)
        self.assertEqual(self.client.get("/api/esp32/commands").json()["commands"], [])

    def test_generated_seed_is_pushed_from_server(self):
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": 0})
            self.assertEqual(ws.receive_json()["commands"], [])
            ws.send_json({"after_id": 0})
            for seed in (0, 42, 9999):
                with patch("main.secrets.randbelow", return_value=seed) as generator:
                    response = self.client.post("/api/seed/generate")
                    generator.assert_called_once_with(10000)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(set(response.json()), {"command_id"})
                batch = ws.receive_json()
                self.assertEqual(len(batch["commands"]), 1)
                self.assertEqual(batch["commands"][0]["type"], "seed.set")
                self.assertEqual(batch["commands"][0]["payload"], {"seed": seed})
                self.assertEqual(batch["next_after_id"], response.json()["command_id"])
                ws.send_json({"after_id": batch["next_after_id"]})

    def test_commands_survive_restart(self):
        self.client.put("/api/difficulty", json={"level": "hard"})
        with TestClient(main.app) as second:
            commands = second.get("/api/esp32/commands").json()["commands"]
            self.assertEqual(len(commands), 1)
            self.assertEqual(commands[0]["payload"]["level"], "hard")

    def test_timer_adjust_only_queues_delta(self):
        for delta in (-10, 10):
            self.assertEqual(self.client.post("/api/timer/adjust", json={"delta_seconds": delta}).status_code, 200)
        for delta in (0, 11, True, 10.5, "10"):
            self.assertEqual(self.client.post("/api/timer/adjust", json={"delta_seconds": delta}).status_code, 422)
        commands = self.client.get("/api/esp32/commands").json()["commands"]
        self.assertEqual([c["type"] for c in commands], ["timer.adjust", "timer.adjust"])
        self.assertEqual([c["payload"] for c in commands], [{"delta_seconds": -10}, {"delta_seconds": 10}])

    def test_melodies_are_queued_as_complete_sequences(self):
        melodies = self.client.get("/api/buzzer/melodies").json()
        for melody in melodies:
            response = self.client.post(f"/api/buzzer/melodies/{melody['id']}/play")
            self.assertEqual(response.status_code, 200)
        commands = self.client.get("/api/esp32/commands").json()["commands"]
        self.assertEqual(len(commands), len(melodies))
        for command, melody in zip(commands, melodies):
            self.assertEqual(command["type"], "buzzer.sequence")
            self.assertEqual(command["payload"]["notes"], melody["notes"])
            self.assertLessEqual(len(melody["notes"]), 16)
            for note in melody["notes"]:
                self.assertGreaterEqual(note["frequency_hz"], 20)
                self.assertLessEqual(note["frequency_hz"], 20000)
                self.assertGreaterEqual(note["duration_seconds"], 0.05)
                self.assertLessEqual(note["duration_seconds"], 60)
                self.assertGreaterEqual(note["pause_seconds"], 0)
                self.assertLessEqual(note["pause_seconds"], 10)
        self.assertIn("explosion", {m["id"] for m in melodies})
        # ESP32 polls ten commands and rejects responses over 8192 bytes.
        largest = max(commands, key=lambda command: len(json.dumps(command)))
        worst_page = {"commands": [{**largest, "id": 18446744073709551615}] * 10,
                      "next_after_id": 18446744073709551615}
        self.assertLessEqual(len(json.dumps(worst_page).encode()), 8192)
        self.assertEqual([n["frequency_hz"] for n in commands[0]["payload"]["notes"]], [523, 659, 784, 1047])
        self.assertEqual([n["frequency_hz"] for n in commands[1]["payload"]["notes"]], [392, 330, 262, 196])
        self.assertEqual(self.client.post("/api/buzzer/melodies/unknown/play").status_code, 404)

    def test_all_palette_colors_can_be_sent(self):
        colors = self.client.get("/api/colors").json()
        self.assertEqual(len(colors), 10)
        for color in colors:
            self.assertEqual(self.client.put("/api/color", json={"color": color["color"]}).status_code, 200)
        commands = self.client.get("/api/esp32/commands").json()["commands"]
        for command, color in zip(commands, colors):
            self.assertEqual(command["type"], "color.set")
            self.assertEqual(command["payload"], color)
        self.assertEqual(commands[-1]["payload"]["rgb"], [0, 0, 0])
        self.assertEqual(self.client.put("/api/color", json={"color": "invalid"}).status_code, 422)

    def test_wires_generation_is_pushed_to_esp32(self):
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": 0})
            self.assertEqual(ws.receive_json()["commands"], [])
            ws.send_json({"after_id": 0})
            for level, seed in (("easy", 0), ("medium", 42), ("hard", 9999)):
                with patch("main.secrets.randbelow", return_value=seed) as generator:
                    response = self.client.post("/api/wires/generate", json={"level": level})
                    generator.assert_called_once_with(10000)
                self.assertEqual(response.status_code, 200)
                batch = ws.receive_json()
                self.assertEqual(len(batch["commands"]), 1)
                self.assertEqual(batch["commands"][0]["type"], "wires.generate")
                self.assertEqual(batch["commands"][0]["payload"], {"seed": seed, "level": level})
                self.assertEqual(batch["commands"][0]["id"], response.json()["command_id"])
                ws.send_json({"after_id": batch["next_after_id"]})

    def test_wires_generation_requires_valid_difficulty(self):
        for body in ({}, {"level": "unknown"}, {"level": True}, {"level": "easy", "seed": 42}):
            self.assertEqual(self.client.post("/api/wires/generate", json=body).status_code, 422)
        self.assertEqual(self.client.post("/api/wires/generate").status_code, 422)
        self.assertEqual(self.client.get("/api/esp32/commands").json()["commands"], [])

    def test_websocket_pushes_timer_adjust_without_polling(self):
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": 0})
            self.assertEqual(ws.receive_json(), {"commands": [], "next_after_id": 0})
            ws.send_json({"after_id": 0})
            started = time.monotonic()
            response = self.client.post("/api/timer/adjust", json={"delta_seconds": 10})
            batch = ws.receive_json()
            self.assertLess(time.monotonic() - started, 1.5)
            self.assertEqual(batch["commands"][0]["type"], "timer.adjust")
            self.assertEqual(batch["commands"][0]["payload"], {"delta_seconds": 10})
            self.assertEqual(batch["next_after_id"], response.json()["command_id"])
            # A write while the device is acknowledging must not be lost.
            self.client.post("/api/timer/stop")
            ws.send_json({"after_id": batch["next_after_id"]})
            following = ws.receive_json()
            self.assertEqual(following["commands"][0]["type"], "timer.stop")
            ws.send_json({"after_id": following["next_after_id"]})

    def test_websocket_replays_pages_and_resumes_after_reconnect(self):
        for _ in range(10):
            self.client.post("/api/timer/adjust", json={"delta_seconds": 10})
        cursor = 0
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": cursor})
            for count in (4, 4, 2):
                batch = ws.receive_json()
                self.assertEqual([c["id"] for c in batch["commands"]], list(range(cursor+1, cursor+count+1)))
                cursor = batch["next_after_id"]
                ws.send_json({"after_id": cursor})
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": cursor})
            self.assertEqual(ws.receive_json(), {"commands": [], "next_after_id": cursor})
            ws.send_json({"after_id": cursor})
            self.client.post("/api/timer/start")
            batch = ws.receive_json()
            self.assertEqual([c["id"] for c in batch["commands"]], [11])
            ws.send_json({"after_id": 11})

    def test_websocket_rejects_invalid_cursor_and_ack(self):
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": True})
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        self.client.post("/api/timer/start")
        with self.client.websocket_connect("/api/esp32/commands/ws") as ws:
            ws.send_json({"after_id": 0})
            ws.receive_json()
            ws.send_json({"after_id": 999})
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()


if __name__ == "__main__":
    unittest.main()
