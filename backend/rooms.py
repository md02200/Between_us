import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Optional


MAX_PLAYERS = 10
RECONNECT_GRACE_SECONDS = 30
ANSWER_SECONDS = 20
SCORING_SECONDS = 6
MAX_ROOMS = 300
ROUND_OPTIONS = (1, 2, 3, 5)
DEFAULT_ROUNDS = 2
QUESTION_MAX = 280
ANSWER_MAX = 280
NAME_MIN = 2
NAME_MAX = 20
ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

RATING_POINTS = {
    "correct": 20,
    "half": 10,
    "wrong": 0,
}


def _now() -> float:
    return time.time()


def _make_id(length: int = 6) -> str:
    return "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(length))


def _sanitize(text: str, max_len: int) -> str:
    cleaned = " ".join((text or "").strip().split())
    return cleaned[:max_len]


@dataclass
class Player:
    id: str
    name: str
    session_token: str
    sid: Optional[str] = None
    score: int = 0
    connected: bool = True
    disconnected_at: Optional[float] = None
    last_seen: float = field(default_factory=_now)

    def public(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "score": self.score,
            "connected": self.connected,
        }


@dataclass
class Room:
    id: str
    host_id: str
    players: list = field(default_factory=list)
    phase: str = "lobby"
    turn_index: int = 0
    question: str = ""
    asker_id: Optional[str] = None
    answers: dict = field(default_factory=dict)
    ratings: dict = field(default_factory=dict)
    last_round: list = field(default_factory=list)
    deadline: Optional[float] = None
    timer_task: Optional[asyncio.Task] = None
    created_at: float = field(default_factory=_now)
    rounds: int = DEFAULT_ROUNDS
    turns_played: int = 0
    turns_total: int = 0
    scoring_task: Optional[asyncio.Task] = None

    def get_player(self, player_id: str) -> Optional[Player]:
        return next((p for p in self.players if p.id == player_id), None)

    def get_by_token(self, token: str) -> Optional[Player]:
        return next((p for p in self.players if p.session_token == token), None)

    def get_by_sid(self, sid: str) -> Optional[Player]:
        return next((p for p in self.players if p.sid == sid), None)

    def connected_players(self) -> list:
        return [p for p in self.players if p.connected]

    def asker(self) -> Optional[Player]:
        return self.get_player(self.asker_id) if self.asker_id else None

    def expected_answerers(self) -> list:
        return [p for p in self.connected_players() if p.id != self.asker_id]

    def winner_ids(self) -> list:
        if not self.players:
            return []
        best = max(p.score for p in self.players)
        return [p.id for p in self.players if p.score == best]

    def public_state(self, viewer_id: Optional[str] = None) -> dict:
        remaining = None
        if self.phase in ("answering", "scoring") and self.deadline:
            remaining = max(0, round(self.deadline - _now(), 2))

        answers_out = []
        if self.phase == "ranking":
            is_asker = viewer_id == self.asker_id
            for pid, text in self.answers.items():
                player = self.get_player(pid)
                answers_out.append({
                    "player_id": pid,
                    "name": player.name if player else "?",
                    "text": text if is_asker else None,
                    "rated": pid in self.ratings,
                    "rating": self.ratings.get(pid),
                })

        return {
            "id": self.id,
            "host_id": self.host_id,
            "phase": self.phase,
            "players": [p.public() for p in self.players],
            "turn_index": self.turn_index,
            "question": self.question,
            "asker_id": self.asker_id,
            "deadline": self.deadline,
            "remaining": remaining,
            "answer_count": len(self.answers),
            "answer_total": len(self.expected_answerers()) if self.phase == "answering" else 0,
            "answers": answers_out,
            "last_round": self.last_round,
            "max_players": MAX_PLAYERS,
            "has_answered": bool(viewer_id and viewer_id in self.answers),
            "rounds": self.rounds,
            "turns_played": self.turns_played,
            "turns_total": self.turns_total,
            "phase_seconds": SCORING_SECONDS if self.phase == "scoring" else ANSWER_SECONDS,
            "winner_ids": self.winner_ids() if self.phase == "finished" else [],
        }


class RoomManager:
    def __init__(self):
        self.rooms: dict[str, Room] = {}
        self.token_index: dict[str, str] = {}
        self.lock = asyncio.Lock()

    def _unique_room_id(self) -> str:
        for _ in range(40):
            code = _make_id(6)
            if code not in self.rooms:
                return code
        return _make_id(8)

    async def create_room(self, name: str, sid: str) -> tuple[Room, Player]:
        name = _sanitize(name, NAME_MAX)
        if len(name) < NAME_MIN:
            raise ValueError("name_short")
        async with self.lock:
            if len(self.rooms) >= MAX_ROOMS:
                raise ValueError("server_busy")
            if self._by_sid_locked(sid)[1]:
                raise ValueError("already_in_room")
            room_id = self._unique_room_id()
            player = Player(
                id=_make_id(8),
                name=name,
                session_token=secrets.token_urlsafe(24),
                sid=sid,
            )
            room = Room(id=room_id, host_id=player.id, players=[player])
            self.rooms[room_id] = room
            self.token_index[player.session_token] = room_id
            return room, player

    async def join_room(self, room_id: str, name: str, sid: str) -> tuple[Room, Player]:
        name = _sanitize(name, NAME_MAX)
        if len(name) < NAME_MIN:
            raise ValueError("name_short")
        room_id = (room_id or "").strip().upper()
        async with self.lock:
            if self._by_sid_locked(sid)[1]:
                raise ValueError("already_in_room")
            room = self.rooms.get(room_id)
            if not room:
                raise ValueError("room_not_found")
            if len(room.players) >= MAX_PLAYERS:
                raise ValueError("room_full")
            if any(p.name.lower() == name.lower() for p in room.players):
                raise ValueError("name_taken")
            player = Player(
                id=_make_id(8),
                name=name,
                session_token=secrets.token_urlsafe(24),
                sid=sid,
            )
            room.players.append(player)
            self.token_index[player.session_token] = room_id
            return room, player

    async def reconnect(self, token: str, sid: str) -> tuple[Room, Player]:
        async with self.lock:
            room_id = self.token_index.get(token)
            if not room_id:
                raise ValueError("session_expired")
            room = self.rooms.get(room_id)
            if not room:
                self.token_index.pop(token, None)
                raise ValueError("session_expired")
            player = room.get_by_token(token)
            if not player:
                raise ValueError("session_expired")
            if not player.connected and player.disconnected_at:
                elapsed = _now() - player.disconnected_at
                if elapsed > RECONNECT_GRACE_SECONDS:
                    self._remove_player_locked(room, player)
                    raise ValueError("session_expired")
            player.sid = sid
            player.connected = True
            player.disconnected_at = None
            player.last_seen = _now()
            return room, player

    async def heartbeat(self, sid: str) -> Optional[Room]:
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not player:
                return None
            player.last_seen = _now()
            player.connected = True
            player.disconnected_at = None
            return room

    async def mark_disconnect(self, sid: str) -> Optional[tuple[Room, Player]]:
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not player:
                return None
            player.connected = False
            player.disconnected_at = _now()
            player.sid = None
            self._progress_locked(room)
            return room, player

    async def expire_if_needed(self, room_id: str, player_id: str) -> Optional[tuple[Room, Player]]:
        async with self.lock:
            room = self.rooms.get(room_id)
            if not room:
                return None
            player = room.get_player(player_id)
            if not player or player.connected:
                return None
            if not player.disconnected_at:
                return None
            if _now() - player.disconnected_at < RECONNECT_GRACE_SECONDS:
                return None
            self._remove_player_locked(room, player)
            return room, player

    async def leave(self, sid: str) -> Optional[tuple[Room, Player]]:
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not player:
                return None
            self._remove_player_locked(room, player)
            return room, player

    def _remove_player_locked(self, room: Room, player: Player) -> None:
        self.token_index.pop(player.session_token, None)
        was_asker = room.asker_id == player.id
        idx = next((i for i, p in enumerate(room.players) if p.id == player.id), None)
        if idx is not None:
            room.players.pop(idx)
            # keep turn_index pointing at the same seat (or just before it if the asker left)
            if idx <= room.turn_index:
                room.turn_index -= 1
        room.answers.pop(player.id, None)
        room.ratings.pop(player.id, None)
        if not room.players:
            self._cancel_timer(room)
            self.rooms.pop(room.id, None)
            return
        room.turn_index %= len(room.players)
        if room.host_id == player.id:
            room.host_id = next((p for p in room.players if p.connected), room.players[0]).id
        if room.phase in ("lobby", "finished"):
            return
        if len(room.connected_players()) < 2:
            self._reset_to_lobby(room)
            return
        if was_asker and room.phase in ("question", "answering", "ranking"):
            self._finish_turn_locked(room)
        else:
            self._progress_locked(room)

    def _progress_locked(self, room: Room) -> None:
        """Move the round on if everything it was still waiting for is already done."""
        if room.phase == "answering" and self._all_answered_locked(room):
            self._begin_ranking_locked(room)
        elif room.phase == "ranking":
            if not room.answers:
                self._finish_turn_locked(room)
            elif set(room.answers).issubset(room.ratings):
                self._apply_scores_locked(room)

    def _finish_turn_locked(self, room: Room) -> None:
        room.turns_played += 1
        if room.turns_played >= room.turns_total:
            self._finish_game_locked(room)
        else:
            self._advance_turn_locked(room)

    def _finish_game_locked(self, room: Room) -> None:
        self._cancel_timer(room)
        room.phase = "finished"
        room.asker_id = None
        room.question = ""
        room.answers = {}
        room.ratings = {}
        room.deadline = None

    def _reset_to_lobby(self, room: Room) -> None:
        self._cancel_timer(room)
        room.phase = "lobby"
        room.question = ""
        room.asker_id = None
        room.answers = {}
        room.ratings = {}
        room.last_round = []
        room.deadline = None
        room.turn_index = 0
        room.turns_played = 0
        room.turns_total = 0

    def _by_sid_locked(self, sid: str) -> tuple[Optional[Room], Optional[Player]]:
        for room in self.rooms.values():
            player = room.get_by_sid(sid)
            if player:
                return room, player
        return None, None

    def _cancel_timer(self, room: Room) -> None:
        task, room.timer_task = room.timer_task, None
        # never cancel the task that is calling us (the answer timer closes its own round)
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def start_game(self, sid: str) -> Room:
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not room or not player:
                raise ValueError("not_in_room")
            if player.id != room.host_id:
                raise ValueError("not_host")
            if room.phase != "lobby":
                raise ValueError("already_started")
            if len(room.connected_players()) < 2:
                raise ValueError("need_players")
            for p in room.players:
                p.score = 0
            room.last_round = []
            room.turns_played = 0
            room.turns_total = room.rounds * len(room.players)
            room.turn_index = 0
            self._begin_question_locked(room)
            return room

    def _next_connected_index(self, room: Room, start: int) -> int:
        n = len(room.players)
        if n == 0:
            return 0
        for i in range(n):
            idx = (start + i) % n
            if room.players[idx].connected:
                return idx
        return start % n if n else 0

    def _begin_question_locked(self, room: Room) -> None:
        self._cancel_timer(room)
        if not room.players:
            return
        room.turn_index = self._next_connected_index(room, room.turn_index)
        asker = room.players[room.turn_index]
        room.phase = "question"
        room.asker_id = asker.id
        room.question = ""
        room.answers = {}
        room.ratings = {}
        room.deadline = None

    def _advance_turn_locked(self, room: Room) -> None:
        if not room.players:
            return
        room.turn_index = self._next_connected_index(room, room.turn_index + 1)
        self._begin_question_locked(room)

    async def submit_question(self, sid: str, text: str) -> Room:
        text = _sanitize(text, QUESTION_MAX)
        if not text:
            raise ValueError("empty_question")
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not room or not player:
                raise ValueError("not_in_room")
            if room.phase != "question":
                raise ValueError("wrong_phase")
            if player.id != room.asker_id:
                raise ValueError("not_asker")
            room.question = text
            room.phase = "answering"
            room.answers = {}
            room.ratings = {}
            room.deadline = _now() + ANSWER_SECONDS
            if self._all_answered_locked(room):
                self._begin_ranking_locked(room)
            return room

    async def submit_answer(self, sid: str, text: str) -> tuple[Room, bool]:
        text = _sanitize(text, ANSWER_MAX)
        if not text:
            raise ValueError("empty_answer")
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not room or not player:
                raise ValueError("not_in_room")
            if room.phase != "answering":
                raise ValueError("wrong_phase")
            if player.id == room.asker_id:
                raise ValueError("asker_cannot_answer")
            if player.id in room.answers:
                raise ValueError("already_answered")
            if _now() > (room.deadline or 0) + 0.5:
                raise ValueError("time_up")
            room.answers[player.id] = text
            done = self._all_answered_locked(room)
            if done:
                self._begin_ranking_locked(room)
            return room, done

    def _all_answered_locked(self, room: Room) -> bool:
        expected = {p.id for p in room.expected_answerers()}
        if not expected:
            return True
        return expected.issubset(room.answers.keys())

    def _begin_ranking_locked(self, room: Room) -> None:
        self._cancel_timer(room)
        room.phase = "ranking"
        room.deadline = None
        if not room.answers:
            self._finish_turn_locked(room)

    async def close_answering(self, room_id: str) -> Optional[Room]:
        async with self.lock:
            room = self.rooms.get(room_id)
            if not room or room.phase != "answering":
                return None
            if room.deadline and _now() < room.deadline - 0.05:
                return None
            self._begin_ranking_locked(room)
            return room

    async def rate_answer(self, sid: str, target_id: str, rating: str) -> tuple[Room, bool]:
        if rating not in RATING_POINTS:
            raise ValueError("bad_rating")
        async with self.lock:
            room, player = self._by_sid_locked(sid)
            if not room or not player:
                raise ValueError("not_in_room")
            if room.phase != "ranking":
                raise ValueError("wrong_phase")
            if player.id != room.asker_id:
                raise ValueError("not_asker")
            if target_id not in room.answers:
                raise ValueError("no_answer")
            if target_id in room.ratings:
                raise ValueError("already_rated")
            room.ratings[target_id] = rating
            finished = set(room.answers.keys()).issubset(room.ratings.keys())
            if finished:
                self._apply_scores_locked(room)
            return room, finished

    def _apply_scores_locked(self, room: Room) -> None:
        last_round = []
        for pid, rating in room.ratings.items():
            points = RATING_POINTS[rating]
            target = room.get_player(pid)
            if target:
                target.score += points
                last_round.append({
                    "player_id": pid,
                    "name": target.name,
                    "rating": rating,
                    "points": points,
                    "score": target.score,
                    "answer": room.answers.get(pid, ""),
                })
        room.last_round = last_round
        room.phase = "scoring"
        room.deadline = _now() + SCORING_SECONDS

    async def advance_after_scoring(self, room_id: str) -> Optional[Room]:
        async with self.lock:
            room = self.rooms.get(room_id)
            if not room or room.phase != "scoring":
                return None
            if len(room.connected_players()) < 2:
                self._reset_to_lobby(room)
                return room
            self._finish_turn_locked(room)
            return room

    def _host_locked(self, sid: str) -> tuple[Room, Player]:
        room, player = self._by_sid_locked(sid)
        if not room or not player:
            raise ValueError("not_in_room")
        if player.id != room.host_id:
            raise ValueError("not_host")
        return room, player

    async def set_rounds(self, sid: str, rounds) -> Room:
        async with self.lock:
            room, _ = self._host_locked(sid)
            if room.phase != "lobby":
                raise ValueError("wrong_phase")
            try:
                rounds = int(rounds)
            except (TypeError, ValueError):
                raise ValueError("bad_rounds")
            if rounds not in ROUND_OPTIONS:
                raise ValueError("bad_rounds")
            room.rounds = rounds
            return room

    async def end_game(self, sid: str) -> Room:
        async with self.lock:
            room, _ = self._host_locked(sid)
            if room.phase in ("lobby", "finished"):
                raise ValueError("wrong_phase")
            self._finish_game_locked(room)
            return room

    async def play_again(self, sid: str) -> Room:
        async with self.lock:
            room, _ = self._host_locked(sid)
            if room.phase != "finished":
                raise ValueError("wrong_phase")
            for p in room.players:
                p.score = 0
            self._reset_to_lobby(room)
            return room

    def get_room(self, room_id: str) -> Optional[Room]:
        return self.rooms.get((room_id or "").strip().upper())
