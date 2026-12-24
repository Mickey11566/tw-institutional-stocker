# -*- coding: utf-8 -*-
"""執行：python -m unittest test_update_broker（不會連網路）"""
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import pandas as pd

import update_broker as b


def trades(rows):
    return pd.DataFrame(rows, columns=["date", "stock_code", "net_vol"]).assign(broker_name="凱基")


class BrokerDateTest(unittest.TestCase):
    def test_用頁面上寫的日期_跨年也對(self):
        page = trades([["12/24", "2330", 1], ["12/24", "2317", 1], ["12/23", "2454", 1]])
        self.assertEqual(b.page_trade_date(page, date(2026, 12, 24)), "2026-12-24")
        self.assertEqual(b.page_trade_date(trades([["12/31", "2330", 1]]), date(2027, 1, 2)), "2026-12-31")
        self.assertEqual(b.page_trade_date(trades([["1/5", "2330", 1]]), date(2027, 1, 5)), "2027-01-05")
        with mock.patch.object(b, "get_latest_trade_date", return_value="2026-12-23"):
            self.assertEqual(b.page_trade_date(trades([["", "2330", 1]]), date(2026, 12, 24)), "2026-12-23")

    def test_不會蓋掉前一天_同一檔不會變兩檔(self):
        today = date.today()
        prev, now = (today - timedelta(days=1)), today
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "h.csv")
            trades([[prev.strftime("%m/%d"), "2330", 5]]).assign(full_date=prev.isoformat()).to_csv(path, index=False)
            # 法人還停在前一天，分點頁面已經是今天的；有一檔還沒更新
            with mock.patch.object(b, "get_latest_trade_date", return_value=prev.isoformat()):
                out = b.build_broker_history(trades([[now.strftime("%m/%d"), "2330", 7], [now.strftime("%m/%d"), "2317", 2], [prev.strftime("%m/%d"), "2454", 9]]), path)
        self.assertEqual(out.groupby("full_date")["net_vol"].sum().to_dict(), {prev.isoformat(): 5, now.isoformat(): 9})
        self.assertEqual(out.groupby("stock_code")["net_vol"].sum().to_dict(), {"2317": 2, "2330": 12})


if __name__ == "__main__":
    unittest.main()
