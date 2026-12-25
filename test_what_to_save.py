# -*- coding: utf-8 -*-
"""執行：python -m unittest test_what_to_save"""
import unittest

from what_to_save import decide


class WhatToSaveTest(unittest.TestCase):
    def test_大檔一天只在晚上10點以後存一次(self):
        def run(final, at, saved="2026-12-23"):
            return decide({"date": "2026-12-24", "final": final, "updated_at": f"{at}:00+08:00"}, {"date": "2026-12-23"}, saved)

        self.assertEqual(run(False, "2026-12-24T18:20"), "light")
        self.assertEqual(run(True, "2026-12-24T21:05"), "light")  # 上櫃外資持股 22:00 還會更新
        self.assertEqual(run(False, "2026-12-24T22:15"), "light")
        self.assertEqual(run(True, "2026-12-24T22:15"), "all")
        self.assertEqual(run(True, "2026-12-25T01:18"), "all")  # 22:10 那次失敗，半夜補存
        self.assertEqual(run(True, "2026-12-25T18:20", saved="2026-12-24"), "light")  # 已經存過、休市日

    def test_抓到的比已經存的舊_不存(self):
        with self.assertRaises(SystemExit):
            decide({"date": "2026-12-23", "final": True, "updated_at": "2026-12-24T22:15:00+08:00"}, {"date": "2026-12-24"}, "2026-12-23")


if __name__ == "__main__":
    unittest.main()
