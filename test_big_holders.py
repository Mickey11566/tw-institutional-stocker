# -*- coding: utf-8 -*-
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import update_big_holders as u

HEAD = "\ufeff資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%\n"


def levels(code, big, small, adjust=0, day="20261224", people=99):
    """big：超過 1,000 張的；small：其他人的"""
    rows = {n: (0, 0) for n in range(1, 18)}
    rows[1], rows[15], rows[16], rows[17] = (9, small), (3, big), (1, adjust), (people, big + small + adjust)
    return "".join(f"{day},{code}  ,{n},{people},{shares},0\n" for n, (people, shares) in rows.items())


TAIL = levels("YY0080", 1, 1)  # 完整的檔案最後是英文開頭的代號


class ParseTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(u, "MIN_STOCKS", 1)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reads_big_holders_of_stocks_only(self):
        day, stocks = u.parse(HEAD + levels("2330", 800, 200, adjust=5) + levels("0050", 1, 1) + levels("00632R", 1, 1)
                              + levels("6870", 900, 0, people=1) + TAIL)  # 分割換發中，全部在 1 個帳戶
        self.assertEqual((day, stocks), (date(2026, 12, 24), {"2330": (800, 3, 1005)}))

    def test_rejects_broken_files(self):
        good = levels("2330", 800, 200)
        for text in (good.replace(",17,99,1000", ",17,99,999"), good + levels("2317", 1, 1, day="20261217"),
                     "".join(good.splitlines(True)[:-1]), "<html>"):
            with self.assertRaises((ValueError, KeyError)):
                u.parse(HEAD + text + TAIL if text != "<html>" else text)
        with mock.patch.object(u, "MIN_STOCKS", 2), self.assertRaises(ValueError):
            u.parse(HEAD + good + TAIL)
        with self.assertRaisesRegex(ValueError, "沒下載完"):
            u.parse(HEAD + good)


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(u, "SAVED", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.names = [{"code": c, "name": c, "market": "TWSE"} for c in ("2330", "6870", "9999")]

    def test_first_week_has_no_change(self):
        u.save(date(2026, 12, 24), {"2330": (800, 3, 1000)})
        r = u.build(self.names)
        self.assertEqual((r["since"], r["rows"]), ({}, [{"code": "2330", "name": "2330", "market": "TWSE", "ratio": 80.0, "holders": 3}]))

    def test_change_skips_stocks_whose_total_changed(self):
        u.save(date(2026, 12, 24), {"2330": (800, 3, 1000), "6870": (100, 1, 1000)})
        u.save(date(2026, 12, 31), {"2330": (825, 4, 1000), "6870": (3000, 9, 4000)})  # 6870 一股分成四股
        r = u.build(self.names)
        self.assertEqual(r["since"], {"1": "2026-12-24"})
        self.assertEqual([x.get("change_1") for x in r["rows"]], [2.5, None])

    def test_holiday_weeks_and_missing_weeks(self):
        days = [date(2026, 12, 24), date(2027, 1, 22)]
        self.assertEqual(u.day_before(days, date(2027, 2, 19), 1), date(2027, 1, 22))  # 春節：和上一份比
        self.assertEqual(u.day_before(days, date(2027, 1, 22), 4), date(2026, 12, 24))  # 差一天
        self.assertIsNone(u.day_before(days, date(2027, 3, 12), 4))
        self.assertIsNone(u.day_before([], date(2026, 12, 24), 1))


class MainTest(unittest.TestCase):
    def test_half_downloaded_file_never_replaces_saved_data(self):
        full = HEAD + levels("2330", 1, 9) + levels("2317", 1, 9)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "names.json").write_text("[]", encoding="utf-8")
            with mock.patch.multiple(u, SAVED=tmp / "s", NAMES=tmp / "names.json", OUTPUT=tmp / "out.json", MIN_STOCKS=1):
                u.save(date(2026, 12, 24), {"2330": (800, 3, 1000), "2317": (1, 1, 2)})
                before = (tmp / "s" / "2026-12-24.csv").read_bytes()
                for text in (HEAD + levels("2330", 1, 9), full[:-4], full[:-5], full[:-9], full[:-20], ""):  # 少一檔、切到數字中間
                    with mock.patch.object(u.requests, "get", return_value=mock.Mock(content=text.encode("utf-8"))):
                        u.main()
                    self.assertEqual((tmp / "s" / "2026-12-24.csv").read_bytes(), before, repr(text[-30:]))

    def test_keeps_saved_data_when_source_is_down_or_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "names.json").write_text('[{"code":"2330","name":"台積電","market":"TWSE"}]', encoding="utf-8")
            old = mock.Mock(content=(HEAD + levels("2330", 1, 9, day="20261217") + levels("YY0080", 1, 1, day="20261217")).encode("utf-8"))
            with mock.patch.multiple(u, SAVED=tmp / "s", NAMES=tmp / "names.json", OUTPUT=tmp / "out.json", MIN_STOCKS=1):
                u.save(date(2026, 12, 24), {"2330": (800, 3, 1000)})
                for source, has_error in (({"side_effect": u.requests.ConnectionError("斷線")}, False), ({"return_value": old}, True)):
                    with mock.patch.object(u.requests, "get", **source):
                        u.main()
                    self.assertIn('"date":"2026-12-24"', (tmp / "out.json").read_text(encoding="utf-8"))
                    self.assertEqual('"error"' in (tmp / "out.json").read_text(encoding="utf-8"), has_error)  # 一時連不上不用寄信
                    self.assertEqual(u.saved_days(), [date(2026, 12, 24)])


if __name__ == "__main__":
    unittest.main()
