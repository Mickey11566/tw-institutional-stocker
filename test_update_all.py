# -*- coding: utf-8 -*-
"""執行：python -m unittest test_update_all（不會連網路）"""
import hashlib
import json
import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import pandas as pd

import build_stock_three_inst_latest as latest
import update_all as u

FINAL = '"說明:"\n"本統計資訊含一般、零股、盤後定價、鉅額，不含拍賣、標購。"\n'
EARLY = '"說明:"\n"本統計資訊含一般、零股、盤後定價，不含鉅額、拍賣、標購。"\n'


def flows(rows):
    df = pd.DataFrame(rows, columns=["date", "code", "foreign_net", "trust_net", "dealer_net"])
    return df.assign(date=pd.to_datetime(df["date"]).dt.date, name="", market="TWSE")


class TradingDaysTest(unittest.TestCase):
    def test_missing_day_counts_as_zero_instead_of_reaching_back(self):
        # 2330 每天都有；6108 在 12-22、12-23 法人沒有買賣，官方沒列
        days = ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
        rows = [[d, "2330", 1, 0, 0] for d in days] + [[d, "6108", n, 0, 0] for d, n in (("2026-12-18", 500), ("2026-12-21", 30), ("2026-12-24", 7))]
        df = flows(rows).assign(three_inst_ratio_est=[10, 11, 12, 13, 14, 20, 21, 25], foreign_ratio=[10, 11, 12, 13, 14, 20, 21, 25])
        last = u.add_change_metrics(df, [3, 4]).query("date == @date(2026, 12, 24)", local_dict={"date": date}).set_index("code")
        self.assertEqual(last["foreign_net_sum_3"].to_dict(), {"2330": 3, "6108": 7})
        self.assertEqual(last["foreign_net_sum_4"].to_dict(), {"2330": 4, "6108": 37})
        self.assertEqual(last["foreign_ratio_change_3"].to_dict(), {"2330": 3, "6108": 4})

    def test_newly_listed_stock_is_not_ranked_until_it_has_enough_days(self):
        rows = [[d, "2330", 1, 0, 0] for d in ("2026-12-22", "2026-12-23", "2026-12-24")] + [["2026-12-24", "7999", 9, 0, 0]]
        out = u.add_change_metrics(flows(rows).assign(three_inst_ratio_est=1.0, foreign_ratio=1.0), [2]).set_index("code")
        self.assertTrue(pd.isna(out.loc["7999", "foreign_net_sum_2"]))


class OneMarketMissingTest(unittest.TestCase):
    def test_只抓到一邊_排行先用兩邊都有的那天(self):
        both = [["2026-12-24", "2330", 1, 0, 0], ["2026-12-28", "2330", 2, 0, 0]]
        twse, tpex = flows(both), flows([["2026-12-24", "3260", 5, 0, 0]]).assign(market="TPEX")
        with mock.patch("builtins.print") as log:
            self.assertEqual(u.last_common_day(pd.concat([twse, tpex])), date(2026, 12, 24))
        self.assertIn("::warning::2026-12-28 的買賣超只抓到一邊，排行先用 2026-12-24 的", log.call_args[0][0])
        with mock.patch("builtins.print") as log:
            full = pd.concat([twse, tpex.assign(date=date(2026, 12, 28))])
            self.assertEqual(u.last_common_day(full), date(2026, 12, 28))
        log.assert_not_called()

    def test_沒回應或回空的會再問_三次都不行才放棄(self):
        good, empty = flows([["2026-12-28", "3260", 5, 0, 0]]), u.empty_flows_df()
        day = date(2026, 12, 28)
        with mock.patch.object(u.time, "sleep"), mock.patch("builtins.print"):
            self.assertEqual(len(u.fetch_again(mock.Mock(side_effect=[OSError("斷線"), empty, good]), day)), 1)
            self.assertTrue(u.fetch_again(mock.Mock(side_effect=[empty, empty, empty]), day).empty)
            with self.assertRaises(OSError):
                u.fetch_again(mock.Mock(side_effect=[OSError("斷線")] * 3), day)

    def test_有沒有開盤看證交所的每月成交資訊_問不到當作有(self):
        reply = mock.Mock(json=lambda: {"stat": "OK", "data": [["115/12/24", "1"], ["115/12/28", "1"]]})
        with mock.patch.object(u.SESSION, "get", return_value=reply):
            self.assertTrue(u.is_trading_day(date(2026, 12, 28)))
            self.assertFalse(u.is_trading_day(date(2026, 12, 25)))
        with mock.patch.object(u.SESSION, "get", side_effect=OSError("斷線")), mock.patch("builtins.print"):
            self.assertTrue(u.is_trading_day(date(2026, 12, 28)))

    def test_月初就休市_改看年度休市日(self):
        no_rows = mock.Mock(json=lambda: {"stat": "很抱歉，沒有符合條件的資料!"})
        holidays = mock.Mock(json=lambda: {"stat": "ok", "data": [
            ["2027-01-01", "中華民國開國紀念日", ""],
            ["2027-01-04", "國曆新年開始交易日", ""],
            ["2027-02-01", "農曆春節前最後交易日", ""],
        ]})
        with mock.patch.object(u.SESSION, "get", side_effect=lambda url, **_: holidays if "holiday" in url else no_rows):
            self.assertFalse(u.is_trading_day(date(2027, 1, 1)))
            self.assertTrue(u.is_trading_day(date(2027, 1, 4)))  # 有開盤，資料卻沒出來：要提醒
            self.assertTrue(u.is_trading_day(date(2027, 2, 1)))
            self.assertTrue(u.is_trading_day(date(2027, 3, 2)))  # 不在表裡就是有開盤
        with mock.patch.object(u.SESSION, "get", side_effect=[no_rows, OSError("斷線")]), mock.patch("builtins.print"):
            self.assertTrue(u.is_trading_day(date(2027, 1, 1)))  # 休市日也問不到，當作有


class FinalDataTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "file")
        u.T86_IS_FINAL.clear()
        u.VERSIONS.clear()
        for name in ("META_PATH", "RECENT_DIR", "VERSIONS_PATH"):  # 不要動到真的檔案
            patch = mock.patch.object(u, name, os.path.join(self.dir.name, os.path.basename(getattr(u, name))))
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.dir.cleanup()

    def test_從說明分辨初版和最終版(self):
        self.assertEqual([u.is_final_t86(t) for t in (FINAL, EARLY, "沒有說明")], [True, False, False])

    def test_報表上的日期不對就不能用(self):
        d = date(2026, 12, 24)
        for right in ('"115年12月24日 三大法人買賣超日報"', "115/12/24", "1151224", 1151224):
            u.check_report_date(right, d)
        for wrong in ('"114年12月18日 三大法人買賣超日報"', "115/12/23", "", None):
            with self.assertRaises(ValueError):
                u.check_report_date(wrong, d)

    def test_證交所回了別天的報表_當作沒抓到(self):
        head = '"證券代號","證券名稱","外陸資買賣超股數(不含外資自營商)","外資自營商買賣超股數","投信買賣超股數","自營商買賣超股數","三大法人買賣超股數",\n'
        body = "".join(f'"{c}","名","1","0","0","0","1",\n' for c in range(1101, 2201))
        reply = lambda title: mock.Mock(content=(f'"{title} 三大法人買賣超日報"\n' + head + body).encode("cp950"))
        with mock.patch.object(u.SESSION, "get", return_value=reply("115年12月24日")):
            self.assertEqual(len(u.fetch_twse_t86(date(2026, 12, 24))), 1100)
        with mock.patch.object(u.SESSION, "get", return_value=reply("114年12月18日")), mock.patch.object(u.time, "sleep"):
            with self.assertRaises(ValueError):
                u.fetch_twse_t86(date(2026, 12, 24))

    def test_外資持股_數字跑到隔壁欄的不存_太多就當作沒抓到(self):
        def fetch(n_bad, end=2201):
            rows = [(c, "1,000", "250", "25.00") for c in range(1101, end - n_bad)] + [(c, "750", "1,000", "250") for c in range(end - n_bad, end)]
            text = '"115年12月24日 外資及陸資投資持股統計"\n"證券代號","證券名稱","發行股數","全體外資及陸資持有股數","全體外資及陸資持股比率",\n'
            text += "".join(f'"{c}","名","{a}","{b}","{r}",\n' for c, a, b, r in rows)
            with mock.patch.object(u.SESSION, "get", return_value=mock.Mock(content=text.encode("cp950"))):
                return u.fetch_twse_mi_qfiis(date(2026, 12, 24))

        self.assertEqual([len(fetch(0)), len(fetch(55))], [1100, 1045])
        with self.assertRaisesRegex(ValueError, "56 列數字對不上"):
            fetch(56)
        with self.assertRaisesRegex(ValueError, "只有 300 檔，不完整"):
            fetch(0, end=1401)

    def test_有最終版之後又拿到初版_當作沒抓到(self):
        head = '"115年12月24日 三大法人買賣超日報"\n"證券代號","證券名稱","外陸資買賣超股數(不含外資自營商)","外資自營商買賣超股數","投信買賣超股數","自營商買賣超股數","三大法人買賣超股數",\n'
        body = "".join(f'"{c}","名","1","0","0","0","1",\n' for c in range(1101, 2201))
        with open(u.META_PATH, "w", encoding="utf-8") as f:
            json.dump({"date": "2026-12-24", "flows_final": True}, f)
        fetch = lambda note: mock.patch.object(u.SESSION, "get", return_value=mock.Mock(content=(head + body + note).encode("cp950")))
        with fetch(EARLY), mock.patch.object(u.time, "sleep"), self.assertRaises(ValueError):
            u.fetch_twse_t86(date(2026, 12, 24))
        with fetch(FINAL):
            self.assertEqual(len(u.fetch_twse_t86(date(2026, 12, 24))), 1100)

    def test_每次都有壞列_留下哪一次就記那一次是不是最終版(self):
        d = date(2026, 12, 24)
        def once(rows, final):
            def run(day):
                u.T86_IS_FINAL[day] = final
                return u.empty_flows_df(), rows
            return run
        attempts = [once(1, True), once(3, False), once(2, False)]
        with mock.patch.object(u, "_fetch_twse_t86_once", side_effect=lambda day: attempts.pop(0)(day)), mock.patch.object(u.time, "sleep"):
            u.fetch_twse_t86(d)
        self.assertTrue(u.T86_IS_FINAL[d])

    def test_有最終版的日子不能換回初版(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"date": "2026-12-24", "flows_final": True}, f)
        self.assertEqual([u.must_be_final(date(2026, 12, d), self.path) for d in (23, 24, 25)], [True, True, False])
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"date": "2026-12-24", "flows_final": False}, f)
        self.assertEqual([u.must_be_final(date(2026, 12, d), self.path) for d in (23, 24)], [True, False])
        self.assertFalse(u.must_be_final(date(2026, 12, 23), self.path + "不存在"))

    def test_百分號不會變成0(self):
        self.assertEqual(u.numeric_series(pd.Series(["87.79%", "1,234", "--"]), to_float=True).tolist(), [87.79, 1234.0, 0.0])

    def test_最近三個交易日每次都重抓(self):
        pd.DataFrame({"date": ["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]}).to_csv(self.path, index=False)
        days = u.calc_fetch_dates(self.path, date(2026, 12, 24))
        self.assertEqual([d.day for d in days], [21, 22, 23, 24])

    def test_重抓到的蓋掉舊的_沒抓到的保留(self):
        flows([["2026-12-23", "3037", 1, 100, 0], ["2026-12-23", "1101", 5, 0, 0]]).to_csv(self.path, index=False)
        out = u.append_history(flows([["2026-12-23", "3037", 1, -1666, 0]]), self.path, ["date", "code", "market"])
        self.assertEqual(out.set_index("code")["trust_net"].to_dict(), {"1101": 0, "3037": -1666})

    def test_換成新版以後_再拿到舊版就當作沒抓到(self):
        day, version = date(2026, 12, 24), lambda ratio: pd.DataFrame({"code": ["8050", "5274"], "foreign_ratio": [ratio, 50.0]})
        old, new = version(14.48), version(16.69)  # 廣積 18:00 版、22:00 版
        for df in (old, old, new, new):
            self.assertIs(u.check_version("tpex_foreign", day, df), df)
        with self.assertRaisesRegex(ValueError, "舊版"):
            u.check_version("tpex_foreign", day, old)
        u.check_version("tpex_foreign", day, new.iloc[::-1])  # 順序不同還是同一版
        u.check_version("tpex_foreign", date(2026, 12, 23), old)  # 別天的不算
        u.save_versions(day)
        u.load_versions()  # 下一次執行也記得
        with self.assertRaises(ValueError):
            u.check_version("tpex_foreign", day, old)
        self.assertTrue(u.check_version("tpex_foreign", day, old.iloc[0:0]).empty)
        u.save_versions(date(2027, 1, 24))  # 超過 30 天的不留
        with open(u.VERSIONS_PATH, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {})

    def test_沒看過但檔數變少的外資持股也是舊版(self):
        day, rows = date(2026, 12, 24), lambda n: pd.DataFrame({"code": [str(1000 + i) for i in range(n)], "foreign_ratio": 1.5})
        u.check_version("tpex_foreign", day, rows(904), newer_has_more=True)  # 第一次就拿到新版
        with self.assertRaises(ValueError):
            u.check_version("tpex_foreign", day, rows(901), newer_has_more=True)
        u.check_version("tpex_foreign", day, rows(904), newer_has_more=True)  # 新版還是收
        u.check_version("tpex_flows", day, rows(904))
        u.check_version("tpex_flows", day, rows(901))  # 買賣超的檔數不能分辨新舊，沒看過就當作新的

    def test_版本碼在每台電腦都一樣(self):
        u.check_version("tpex_foreign", date(2026, 12, 24), pd.DataFrame({"code": ["8050"], "foreign_ratio": [16.69]}))
        expected = hashlib.md5(b"code,foreign_ratio\n8050,16.69\n").hexdigest()[:12] + "/1"  # 換行不能是 Windows 的
        self.assertEqual(u.VERSIONS, {"tpex_foreign 2026-12-24": [expected]})

    def test_最近幾天另外存小檔_開始前先放回歷史檔(self):
        days = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
        path = os.path.join(self.dir.name, "tpex_flows.csv")
        flows([[d, "0050", 1, 0, 0] for d in days[:3]]).to_csv(path, index=False)  # 大檔只存到 12/23
        u.restore_recent(path)  # 還沒有小檔，不動
        latest_rows = flows([[d, "0050", 2, 0, 0] for d in days])
        u.save_recent(path, latest_rows)
        u.restore_recent(path)
        out = pd.read_csv(path, dtype={"code": str})
        self.assertEqual(dict(zip(out["date"], out["foreign_net"])), dict(zip(days, [1, 2, 2, 2])))
        self.assertEqual(out["code"].unique().tolist(), ["0050"])
        os.remove(path)  # 刪掉歷史檔要重建時，不放回去，才會從頭抓
        u.restore_recent(path)
        self.assertFalse(os.path.exists(path))

    def test_四份都沒有的平日是休市日_不再重問(self):
        a, b, target = self.path, self.path + "2", date(2026, 12, 24)
        self.assertEqual(u.closed_days([a, b], target), set())  # 第一次建檔，什麼都還沒有
        opened = [d for d in u.iter_trading_days(date(2026, 11, 30), target) if d.day not in (2, 9, 21)]
        pd.DataFrame({"date": opened, "code": "2330"}).to_csv(a, index=False)
        pd.DataFrame({"date": ["2026-12-02", "2026-12-09"], "code": ["2330", "0000"]}).to_csv(b, index=False)
        # 12/2 另一份有，是漏抓；12/9 只有空殼，是休市；12/21 才過幾天，還要再試
        self.assertEqual(u.closed_days([a, b, a + "不存在"], target), {date(2026, 12, 9)})

    def test_資料裡沒有的代號_舊檔刪掉(self):
        df = u.add_change_metrics(u.build_estimated_holdings(flows([["2026-12-23", "2330", 1, 0, 0]]), pd.DataFrame(
            {"date": [date(2026, 12, 23)], "code": ["2330"], "market": ["TWSE"], "total_shares": [1000], "foreign_ratio": [70.0]})), windows=[20])
        for name in ("2325.json", "2330.json", "說明.txt"):
            open(os.path.join(self.dir.name, name), "w").close()
        u.export_timeseries_by_code(df, out_root=self.dir.name)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["2330.json", "說明.txt"])

    def test_排行同分的照代號排_每台電腦都一樣(self):
        codes = [f"{c:04d}" for c in range(1000, 1300)]
        df = pd.DataFrame({"code": codes, "net": [5] + [1] * 299})
        self.assertEqual(u.top_rows(df, "net", ascending=False)["code"].tolist(), codes[:200])
        self.assertEqual(u.top_rows(df, "net", ascending=True)["code"].tolist(), codes[1:201])

    def test_外資持股還沒公布時用前一天加買賣超估(self):
        f = flows([["2026-12-22", "2330", 10, 0, 0], ["2026-12-23", "2330", -20, 0, 0], ["2026-12-23", "0050", 99, 0, 0]])
        foreign = pd.DataFrame({"date": [date(2026, 12, 22)], "code": ["2330"], "market": ["TWSE"], "total_shares": [1000], "foreign_ratio": [70.0]})
        out = u.build_estimated_holdings(f, foreign).set_index(["code", "date"])
        self.assertAlmostEqual(out.loc[("2330", date(2026, 12, 23)), "foreign_ratio"], 68.0)
        self.assertEqual(out.loc[("2330", date(2026, 12, 23)), "total_shares"], 1000)
        self.assertEqual(out.loc[("0050", date(2026, 12, 23)), "foreign_ratio"], 0)  # 從來沒有外資資料的維持 0

    def test_舊資料裡存成0的上櫃比率用股數算回來(self):
        rows = [["8455", 200, 100, 0.0], ["5274", 200, 0, 0.0], ["3498", 200, 50, 25.5]]
        df = pd.DataFrame(rows, columns=["code", "total_shares", "foreign_shares", "foreign_ratio"]).assign(date="2026-12-23", market="TPEX", name="")
        out = u.build_foreign_master(df.iloc[0:0], df).set_index("code")["foreign_ratio"].to_dict()
        self.assertEqual(out, {"8455": 50.0, "5274": 0.0, "3498": 25.5})

    def test_全部股票都有近20日增減_算不準的不給(self):
        rows = [(3.21456, 68.0), (-45.0, 50.0), (2.0, 388.0), (None, 10.0)]
        self.assertEqual([latest.reliable_change({"three_inst_ratio_change_20": c, "three_inst_ratio": r}) for c, r in rows], [3.2146, None, None, None])

    def meta(self, twse, tpex="2026-12-23"):
        f = flows([["2026-12-23", "2330", 0, 0, 0]])
        foreign = pd.DataFrame({"date": [twse, tpex, "2026-12-24"], "code": ["2330", "8455", "0000"], "market": ["TWSE", "TPEX", "TPEX"]})
        return u.export_meta(f, foreign, self.path)

    def test_上市的買賣超和外資持股都到齊才算最終版(self):
        d = date(2026, 12, 23)
        u.T86_IS_FINAL[d] = True
        self.assertTrue(self.meta("2026-12-23")["final"])
        self.assertFalse(self.meta("2026-12-22")["final"])
        late = self.meta("2026-12-23", tpex="2026-12-22")  # 上櫃公布得很晚，不等它
        self.assertEqual([late["final"], late["foreign_date"], late["otc_foreign_date"]], [True, "2026-12-23", "2026-12-22"])
        u.T86_IS_FINAL[d] = False
        self.assertFalse(self.meta("2026-12-23")["final"])

    def test_只有上櫃的資料_不能算最終版(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"date": "2026-12-24", "flows_final": True}, f)
        f = pd.concat([flows([["2026-12-23", "2330", 0, 0, 0]]), flows([["2026-12-24", "8455", 0, 0, 0]]).assign(market="TPEX")])
        foreign = pd.DataFrame({"date": ["2026-12-24"], "code": ["2330"], "market": ["TWSE"]})
        self.assertFalse(u.export_meta(f, foreign, self.path)["final"])

    def test_這次沒抓到時沿用上次的判斷(self):
        u.T86_IS_FINAL[date(2026, 12, 23)] = True
        self.meta("2026-12-23")
        u.T86_IS_FINAL.clear()
        self.assertTrue(self.meta("2026-12-23")["final"])
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["date"], "2026-12-23")


if __name__ == "__main__":
    unittest.main()
