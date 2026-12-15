import unittest
from types import SimpleNamespace
from xj_v8 import Tracker, Drive


def tracker():
    return Tracker(SimpleNamespace(corner="auto", turn_ms=120, turn_pwm=40,
        straight_ms=250, pulse_ms=50, max_pulse_ms=190, advance_ms=320,
        corner_min_ms=350, corner_limit_ms=2000))


class Tests(unittest.TestCase):
    def test_replay(self):
        # 按截图时间点回放，补入起始双白。
        ctrl = tracker()
        for t, r in [(0,0),(1037,0),(1188,1),(1285,0),(1510,0),
                     (1864,0),(2076,0),(2903,1),(2919,1),(3026,1),(3056,0),(3087,0)]:
            row = ctrl.step(t,0,r)
            self.assertEqual(row[1:], (40,-40) if 1510 <= t < 3087 else (25,25))
        self.assertIn("1577", row[0])

    def test_repeat(self):
        c = tracker()
        for base, pair, wheel in [(0,(0,1),(40,-40)),(4000,(1,0),(-40,40))]:
            for t in range(0,3100,5):
                p=pair if 1100<=t<1200 or 2800<=t<2950 else (0,0)
                self.assertEqual(c.step(base+t,*p)[1:],wheel if 1420<=t<2975 else (25,25))

    def test_cross(self):
        c=tracker()
        for t,p in [(0,0),(900,1),(930,3),(1000,2),(1070,0),(1150,0)]:
            self.assertEqual(c.step(t,p//2,p%2)[1:],(25,25))

    def test_short(self):
        c=tracker()
        c.step(0,0,0)
        c.step(900,1,0)
        self.assertEqual(c.step(945,0,0)[1:],(25,25))
        self.assertEqual(c.step(970,0,0)[1:],(-40,40))
        self.assertEqual(c.step(1090,0,0)[1:],(25,25))

    def test_long(self):
        c=tracker()
        c.step(0,0,0)
        c.step(900,0,1)
        self.assertIn("原地", c.step(1100,0,1)[0])

    def test_timeout(self):
        c=tracker()
        for t,r in [(0,0),(900,1),(1000,0),(1220,0),(1250,0),(3220,0)]:
            row=c.step(t,0,r)
        self.assertIn("超时",row[0])
        self.assertEqual(c.step(3300,1,0)[1:],(0,0))

    def test_width_and_gap(self):
        for width in (50, 55, 97, 175, 190):
            for gap in ((0,0),(1,1)):
                c=tracker()
                for t in range(0,625,5):
                    p=(0,0)
                    if 300<=t<300+width:
                        p=gap if 320<=t<335 else (0,1)
                    row=c.step(t,*p)
                self.assertEqual(row[1:],(40,-40))

    def test_early(self):
        c=tracker()
        c.step(0,0,0)
        self.assertIn("直行仅",c.step(180,1,0)[0])

    def test_opposite(self):
        c=tracker()
        c.step(0,0,0)
        c.step(300,1,0)
        self.assertIn("另一侧",c.step(390,0,1)[0])

    def test_cleanup(self):
        events=[]
        class PWM:
            def __init__(self,*args): pass
            def start(self,n): pass
            def ChangeDutyCycle(self,n): pass
            def stop(self): events.append("停止")
            def __del__(self): events.append("释放")
        gpio=SimpleNamespace(PWM=PWM,LOW=0,OUT=1,setup=lambda *a,**k:None,
                             cleanup=lambda:events.append("清理"))
        drive=Drive(gpio)
        drive.init()
        drive.cleanup()
        self.assertEqual(events,["停止","释放","停止","释放","清理"])


if __name__=="__main__":
    unittest.main()
