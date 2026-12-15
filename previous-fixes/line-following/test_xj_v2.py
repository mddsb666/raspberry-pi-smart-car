"""无需树莓派即可验证双路循迹控制器。"""
import unittest
from unittest.mock import Mock
from xj_v2 import Controller, read_pair


class TestTracking(unittest.TestCase):
    def setUp(self):
        self.step = Controller().step

    def test_center_after_turn(self):
        self.assertEqual(self.step(0, 1, 0), ("左微调", 22, 34))
        self.assertEqual(self.step(50, 0, 0), ("回正", 25, 25))
        self.assertEqual(self.step(130, 0, 0), ("直行", 28, 28))
        self.assertEqual(self.step(150, 1, 1)[0], "确认双黑")
        self.assertEqual(self.step(180, 1, 1)[0], "路口直行")

    def test_mirror(self):
        for pair in [(1, 0), (0, 1)]:
            step = Controller().step
            for ms, wheels in [(0, (22, 34)), (90, (0, 34)), (220, (-30, 30))]:
                self.assertEqual(step(ms, *pair)[1:], wheels if pair[0] else wheels[::-1])
            self.assertEqual(step(850, *pair), ("转向超时", 0, 0))
            self.assertEqual(step(900, 0, 0)[1:], (0, 0))

    def test_corner(self):
        self.step(0, 0, 1)
        self.step(10, 1, 1)
        self.assertEqual(self.step(35, 1, 1), ("右急转", 30, -30))
        self.assertEqual(self.step(50, 1, 0)[0], "左微调")

    def test_timeouts(self):
        for value, end in [(0, 2000), (1, 450)]:
            step = Controller().step
            step(0, value, value)
            self.assertGreater(step(end - 1, value, value)[1], 0)
            self.assertEqual(step(end, value, value)[1:], (0, 0))
            self.assertEqual(step(end + 1, 1, 0)[1:], (0, 0))

    def test_vote(self):
        gpio = Mock()
        gpio.input.side_effect = [1, 0, 0, 1, 1, 0]
        self.assertEqual(read_pair(gpio, (26, 13)), (1, 0))
        self.assertEqual([c.args[0] for c in gpio.input.call_args_list], [26, 13]*3)


if __name__ == "__main__":
    unittest.main()
