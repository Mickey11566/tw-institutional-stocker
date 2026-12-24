# -*- coding: utf-8 -*-
"""執行：python -m unittest test_what_to_save"""
import unittest

from what_to_save import decide


class WhatToSaveTest(unittest.TestCase):
    def test_初版只存小檔_最終版一天存一次大檔(self):
        early, final = {"date": "2026-12-24", "final": False}, {"date": "2026-12-24", "final": True}
        self.assertEqual(decide(early, {"date": "2026-12-23"}, "2026-12-23"), "light")
        self.assertEqual(decide(final, early, "2026-12-23"), "all")
        self.assertEqual(decide(final, final, "2026-12-24"), "light")  # 半夜的補跑、休市日
        self.assertEqual(decide(final, {}, ""), "all")

    def test_抓到的比已經存的舊_不存(self):
        with self.assertRaises(SystemExit):
            decide({"date": "2026-12-23", "final": True}, {"date": "2026-12-24"}, "2026-12-23")


if __name__ == "__main__":
    unittest.main()
