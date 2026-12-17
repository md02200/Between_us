import unittest

from ratelimit import RateLimiter


class RateLimiterTests(unittest.TestCase):
    def test_blocks_after_limit_and_recovers(self):
        rl = RateLimiter(max_events=3, window=10)
        self.assertTrue(all(rl.allow("a", now=t) for t in (0, 1, 2)))
        self.assertFalse(rl.allow("a", now=3))
        self.assertTrue(rl.allow("a", now=11.5))

    def test_keys_are_independent(self):
        rl = RateLimiter(max_events=1, window=10)
        self.assertTrue(rl.allow("a", now=0))
        self.assertTrue(rl.allow("b", now=0))
        self.assertFalse(rl.allow("a", now=1))

    def test_forget_clears_history(self):
        rl = RateLimiter(max_events=1, window=10)
        rl.allow("a", now=0)
        rl.forget("a")
        self.assertTrue(rl.allow("a", now=1))


if __name__ == "__main__":
    unittest.main()
