import asyncio
import time
import unittest

from rooms import RoomManager, RATING_POINTS, SCORING_SECONDS


class RoomFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mgr = RoomManager()

    async def _two_players(self):
        room, host = await self.mgr.create_room("Lina", "sid-host")
        room, guest = await self.mgr.join_room(room.id, "Omar", "sid-guest")
        return room, host, guest

    async def test_create_and_join(self):
        room, host, guest = await self._two_players()
        self.assertEqual(len(room.players), 2)
        self.assertEqual(host.name, "Lina")
        self.assertEqual(guest.name, "Omar")

    async def test_full_round_early_skip(self):
        room, host, guest = await self._two_players()
        room = await self.mgr.start_game("sid-host")
        self.assertEqual(room.phase, "question")
        self.assertEqual(room.asker_id, host.id)

        room = await self.mgr.submit_question("sid-host", "What is my favorite flower?")
        self.assertEqual(room.phase, "answering")

        room, done = await self.mgr.submit_answer("sid-guest", "Rose")
        self.assertTrue(done)
        self.assertEqual(room.phase, "ranking")

        room, finished = await self.mgr.rate_answer("sid-host", guest.id, "correct")
        self.assertTrue(finished)
        self.assertEqual(room.phase, "scoring")
        self.assertEqual(guest.score, RATING_POINTS["correct"])

        room = await self.mgr.advance_after_scoring(room.id)
        self.assertEqual(room.phase, "question")
        self.assertEqual(room.asker_id, guest.id)

    async def test_reconnect_within_grace(self):
        room, host, guest = await self._two_players()
        await self.mgr.mark_disconnect("sid-guest")
        room2, player = await self.mgr.reconnect(guest.session_token, "sid-new")
        self.assertTrue(player.connected)
        self.assertEqual(player.sid, "sid-new")
        self.assertEqual(room2.id, room.id)

    async def test_room_capacity(self):
        room, _ = await self.mgr.create_room("P0", "s0")
        for i in range(1, 10):
            await self.mgr.join_room(room.id, f"P{i}", f"s{i}")
        with self.assertRaises(ValueError):
            await self.mgr.join_room(room.id, "P10", "s10")


class RoundEdgeCaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mgr = RoomManager()

    async def _room(self, n):
        room, host = await self.mgr.create_room("Host", "s0")
        players = [host]
        for i in range(1, n):
            _, p = await self.mgr.join_room(room.id, f"Guest{i}", f"s{i}")
            players.append(p)
        return room, players

    async def _expire_answer_window(self, room):
        room.deadline = time.time() - 1
        return await self.mgr.close_answering(room.id)

    async def test_leaving_unrated_answerer_does_not_freeze_ranking(self):
        room, (host, g1, g2) = await self._room(3)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        await self.mgr.submit_answer("s1", "a")
        await self.mgr.submit_answer("s2", "b")
        await self.mgr.rate_answer("s0", g1.id, "correct")
        await self.mgr.leave("s2")
        self.assertEqual(room.phase, "scoring")
        self.assertEqual(g1.score, RATING_POINTS["correct"])

    async def test_all_answers_removed_skips_the_turn(self):
        room, (host, g1, g2) = await self._room(3)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        await self.mgr.submit_answer("s1", "a")
        await self._expire_answer_window(room)
        self.assertEqual(room.phase, "ranking")
        await self.mgr.leave("s1")
        self.assertEqual(room.phase, "question")
        self.assertEqual(room.asker_id, g2.id)

    async def test_answer_timeout_without_answers_moves_to_next_asker(self):
        room, (host, g1) = await self._room(2)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        await self._expire_answer_window(room)
        self.assertEqual(room.phase, "question")
        self.assertEqual(room.asker_id, g1.id)
        self.assertEqual(room.turns_played, 1)

    async def test_timer_task_can_close_its_own_round(self):
        room, _ = await self._room(2)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        room.deadline = time.time() - 1
        finished = []

        async def timer():
            await self.mgr.close_answering(room.id)
            await asyncio.sleep(0)  # stands in for the emit that follows in main.py
            finished.append(True)

        room.timer_task = asyncio.create_task(timer())
        await asyncio.sleep(0.1)
        self.assertEqual(finished, [True])

    async def test_disconnect_of_last_missing_answerer_starts_ranking(self):
        room, _ = await self._room(3)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        await self.mgr.submit_answer("s1", "a")
        self.assertEqual(room.phase, "answering")
        await self.mgr.mark_disconnect("s2")
        self.assertEqual(room.phase, "ranking")

    async def test_removing_earlier_player_keeps_turn_order(self):
        room, (p0, p1, p2, p3) = await self._room(4)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        await self._expire_answer_window(room)          # P1 asks next
        self.assertEqual(room.asker_id, p1.id)
        await self.mgr.leave("s0")                      # P0 (host) leaves
        self.assertEqual(room.asker_id, p1.id)
        self.assertEqual(room.host_id, p1.id)
        await self.mgr.submit_question("s1", "q2")
        await self._expire_answer_window(room)
        self.assertEqual(room.asker_id, p2.id)

    async def test_asker_leaving_hands_turn_to_next_player(self):
        room, (p0, p1, p2) = await self._room(3)
        await self.mgr.start_game("s0")
        await self.mgr.leave("s0")
        self.assertEqual(room.phase, "question")
        self.assertEqual(room.asker_id, p1.id)

    async def test_scoring_round_reveals_answers_and_has_deadline(self):
        room, (host, guest) = await self._room(2)
        await self.mgr.start_game("s0")
        await self.mgr.submit_question("s0", "q")
        await self.mgr.submit_answer("s1", "Rose")
        await self.mgr.rate_answer("s0", guest.id, "half")
        state = room.public_state(guest.id)
        self.assertEqual(state["last_round"][0]["answer"], "Rose")
        self.assertIsNotNone(state["remaining"])
        self.assertEqual(state["phase_seconds"], SCORING_SECONDS)


class GameLengthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mgr = RoomManager()
        self.room, self.host = await self.mgr.create_room("Host", "s0")
        _, self.guest = await self.mgr.join_room(self.room.id, "Guest", "s1")

    async def _play_turn(self, asker_sid, answerer_sid, answerer):
        await self.mgr.submit_question(asker_sid, "q")
        await self.mgr.submit_answer(answerer_sid, "a")
        await self.mgr.rate_answer(asker_sid, answerer.id, "correct")
        await self.mgr.advance_after_scoring(self.room.id)

    async def test_game_finishes_after_configured_rounds(self):
        await self.mgr.set_rounds("s0", 1)
        await self.mgr.start_game("s0")
        self.assertEqual(self.room.turns_total, 2)
        await self._play_turn("s0", "s1", self.guest)
        self.assertEqual(self.room.phase, "question")
        await self._play_turn("s1", "s0", self.host)
        self.assertEqual(self.room.phase, "finished")
        self.assertEqual(sorted(self.room.winner_ids()), sorted([self.host.id, self.guest.id]))

    async def test_host_can_end_early_and_play_again_resets(self):
        await self.mgr.start_game("s0")
        await self._play_turn("s0", "s1", self.guest)
        with self.assertRaises(ValueError):
            await self.mgr.end_game("s1")               # not the host
        await self.mgr.end_game("s0")
        self.assertEqual(self.room.phase, "finished")
        self.assertEqual(self.room.winner_ids(), [self.guest.id])
        await self.mgr.play_again("s0")
        self.assertEqual(self.room.phase, "lobby")
        self.assertEqual(self.guest.score, 0)
        await self.mgr.start_game("s0")
        self.assertEqual(self.room.turns_played, 0)

    async def test_set_rounds_validation(self):
        with self.assertRaises(ValueError):
            await self.mgr.set_rounds("s0", 7)
        with self.assertRaises(ValueError):
            await self.mgr.set_rounds("s1", 3)           # guest is not the host
        await self.mgr.set_rounds("s0", "3")
        self.assertEqual(self.room.rounds, 3)
        await self.mgr.start_game("s0")
        with self.assertRaises(ValueError):
            await self.mgr.set_rounds("s0", 1)           # game already started

    async def test_same_connection_cannot_join_two_rooms(self):
        with self.assertRaises(ValueError):
            await self.mgr.create_room("Again", "s0")


if __name__ == "__main__":
    unittest.main()
