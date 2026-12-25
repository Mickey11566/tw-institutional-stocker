# -*- coding: utf-8 -*-
"""執行：python -m unittest test_update_broker（不會連網路）"""
import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import pandas as pd

import fetch_broker_data as f
import update_broker as b


def trades(rows):
    return pd.DataFrame(rows, columns=["date", "stock_code", "net_vol"]).assign(
        broker_name="凱基", broker_id="0039", side="buy", rank=1, buy_vol=1, sell_vol=0, pct=1.0)


class BrokerDateTest(unittest.TestCase):
    def test_用頁面上寫的日期_跨年也對(self):
        page = trades([["12/24", "2330", 1], ["12/24", "2317", 1], ["12/23", "2454", 1]])
        self.assertEqual(b.page_trade_date(page, date(2026, 12, 24)), "2026-12-24")
        self.assertEqual(b.page_trade_date(trades([["12/31", "2330", 1]]), date(2027, 1, 2)), "2026-12-31")
        self.assertEqual(b.page_trade_date(trades([["1/5", "2330", 1]]), date(2027, 1, 5)), "2027-01-05")
        with mock.patch.object(b, "get_latest_trade_date", return_value="2026-12-23"):
            self.assertEqual(b.page_trade_date(trades([["", "2330", 1]]), date(2026, 12, 24)), "2026-12-23")

    def test_成交日讀最後更新日_沒有年份就是沒資料(self):
        self.assertEqual(f._page_date("單位：張　最後更新日：2026/12/24</div>"), "12/24")
        self.assertEqual(f._page_date("最後更新日：2027/1/5<"), "01/05")
        self.assertEqual(f._page_date("最後更新日：12/26<"), "")  # 休市日查不到資料時的寫法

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


class BrokerUpdateTest(unittest.TestCase):
    """整支跑一遍，只有「抓網頁」換成假的。answers：（代號, 成交日或 None）→ 買賣超；不在裡面的就是沒回應。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.days = [date.today() - timedelta(days=n) for n in (2, 1)]
        self.prev, self.now = (d.isoformat() for d in self.days)
        for name in ("DATA_DIR", "DOCS_DIR", "BROKER_DATA_DIR"):
            patch = mock.patch.object(b, name, tmp.name)
            patch.start()
            self.addCleanup(patch.stop)
        pd.DataFrame({"date": [self.prev, self.now]}).to_csv(os.path.join(tmp.name, "twse_flows.csv"), index=False)

    def update(self, answers, codes=("2330", "2317", "2454")):
        asked = []

        def page(code, on_date=None):
            asked.append((code, on_date))
            if (code, on_date) not in answers:
                raise TimeoutError("沒有回應")
            day = on_date or self.now
            return trades([[f"{day[5:7]}/{day[8:]}", code, answers[code, on_date]]])

        with mock.patch.object(f, "fetch_broker_trading", page), mock.patch.object(f, "close_browser"), \
                mock.patch.object(b, "HOT_STOCKS", list(codes)), mock.patch("builtins.print"), \
                mock.patch.object(b.time, "sleep"), mock.patch("sys.argv", ["update_broker.py"]):
            b.main()
        return asked

    def saved(self, name):
        with open(os.path.join(b.DOCS_DIR, name), encoding="utf-8") as file:
            return json.load(file)

    def test_重抓時少了幾檔_不會蓋掉原本完整的(self):
        latest = {("2330", None): 5, ("2317", None): 6, ("2454", None): 7}
        self.update({**latest, ("2330", self.prev): 1, ("2317", self.prev): 2, ("2454", self.prev): 3})
        self.update({("2317", None): 60})  # 半夜重抓只有一檔有回應
        self.assertEqual({r["code"]: r["main_net_lots"] for r in self.saved("main_force_latest.json")["data"]},
                         {"2330": 5, "2317": 60, "2454": 7})
        self.assertEqual({r["code"]: (r["net_lots"], r["days"]) for r in self.saved("main_force_rankings.json")["windows"]["3"]},
                         {"2330": (6, 2), "2317": (62, 2), "2454": (10, 2)})
        self.assertEqual(self.saved("broker_trades_latest.json")["count"], 3)
        raw = [n for n in os.listdir(b.BROKER_DATA_DIR) if n.startswith("broker_trades_2")]
        self.assertEqual(raw, [f"broker_trades_{self.now}.csv"])  # 檔名是成交日，不是今天

    def test_沒回應的和以前缺的_指定日期再抓一次(self):
        asked = self.update({("2330", None): 5, ("2317", None): 6, ("2454", self.now): 7, ("2330", self.prev): 1})
        self.assertEqual(asked[3:], [("2454", self.now), ("2330", self.prev), ("2317", self.prev), ("2454", self.prev)])
        self.assertEqual({r["code"]: r["days"] for r in self.saved("main_force_rankings.json")["windows"]["3"]},
                         {"2330": 2, "2317": 1, "2454": 1})

    def test_以前存成50的_補回0050_不會重複計算(self):
        path = os.path.join(b.BROKER_DATA_DIR, "broker_history.csv")
        old = trades([[f"{self.prev[5:7]}/{self.prev[8:]}", code, 4] for code in ("50", "0050")])
        old.assign(full_date=self.prev).to_csv(path, index=False)  # 同一天存了兩種寫法
        asked = self.update({("0050", None): 5}, ["0050"])
        self.assertEqual(asked, [("0050", None)])  # 前一天已經有了，不用再抓
        rows = self.saved("main_force_rankings.json")["windows"]["3"]
        self.assertEqual([(r["code"], r["net_lots"], r["days"]) for r in rows], [("0050", 9, 2)])

    def test_網站整個沒回應就先停(self):
        codes = [str(n) for n in range(1101, 1141)]
        self.assertEqual(len(self.update({}, codes)), b.MAX_FAILS)
        # 只是偶爾沒回應的話要繼續
        answers = {(c, None): 1 for c in codes[::2]}
        self.assertEqual([day for _, day in self.update(answers, codes)].count(None), len(codes))


if __name__ == "__main__":
    unittest.main()
