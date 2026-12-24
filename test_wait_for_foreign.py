# -*- coding: utf-8 -*-
"""執行：python -m unittest test_wait_for_foreign（不會連網路）"""
import unittest
from datetime import date
from unittest import mock

import pandas as pd

import wait_for_foreign as w

EARLY = {"date": "2026-12-24", "final": False}


class WaitTest(unittest.TestCase):
    def run_with(self, replies, meta=EARLY):
        """replies：每次去看拿到的結果；例外代表還沒公布"""
        with mock.patch.object(w.u, "fetch_twse_mi_qfiis", side_effect=replies) as fetch, mock.patch.object(w.time, "sleep") as sleep:
            return w.should_update_again(meta), fetch, sleep

    def test_等到公布就再更新一次(self):
        empty, full = pd.DataFrame(), pd.DataFrame({"code": ["2330"]})
        again, fetch, sleep = self.run_with([KeyError("找不到欄位"), empty, full])
        self.assertTrue(again)
        self.assertEqual([fetch.call_count, sleep.call_count], [3, 2])
        fetch.assert_called_with(date(2026, 12, 24))

    def test_已經是最終版就不用等(self):
        again, fetch, _ = self.run_with([], {"date": "2026-12-24", "final": True})
        self.assertEqual([again, fetch.call_count], [False, 0])

    def test_等太久就放棄(self):
        again, _, sleep = self.run_with(lambda day: pd.DataFrame())
        self.assertFalse(again)
        self.assertEqual(sleep.call_count, w.TRIES)


if __name__ == "__main__":
    unittest.main()
