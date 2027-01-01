# -*- coding: utf-8 -*-
"""晚上補抓最終版用：等證交所公布當天的外資持股。

官方寫 20:00 公布，實際可能更晚（2026-12-24 到 20:30 還沒有），所以每 3 分鐘看一次。
看到公布就先存起來：證交所換版時新舊會交錯，2026-12-30、12-31 都是這裡看到了，
3 分鐘後正式更新時又拿到空的，結果整次失敗。

印出 again=true 代表公布了，workflow 會再更新一次；已經是最終版、或等太久都印 again=false。
"""
import json
import os
import sys
import time
from datetime import date

import update_all as u

EVERY = 180  # 幾秒看一次
TRIES = 35  # 最多看幾次，約 105 分鐘
FOREIGN_PATH = os.path.join(u.DATA_DIR, "twse_foreign.csv")


def save_if_published(day: date) -> bool:
    """公布了就存進歷史檔並回傳 True；之後正式更新就算拿到空的，也有這份可以用。"""
    try:
        df = u.fetch_twse_mi_qfiis(day)
    except Exception as e:  # noqa: BLE001 — 還沒公布或連線失敗，下次再看
        print(f"{day} 的外資持股還沒有：{e}", file=sys.stderr)
        return False
    if df.empty:
        return False
    u.append_history(df, FOREIGN_PATH, ["date", "code", "market"])
    return True


def should_update_again(meta: dict) -> bool:
    if meta["final"]:
        return False
    day = date.fromisoformat(meta["date"])
    for _ in range(TRIES):
        if save_if_published(day):
            return True
        time.sleep(EVERY)
    return False


if __name__ == "__main__":
    with open(u.META_PATH, encoding="utf-8") as f:
        print(f"again={str(should_update_again(json.load(f))).lower()}")
