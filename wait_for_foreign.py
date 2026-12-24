# -*- coding: utf-8 -*-
"""晚上補抓最終版用：等證交所公布當天的外資持股。

官方寫 20:00 公布，實際可能更晚（2026-12-24 到 20:30 還沒有），所以每 3 分鐘看一次。
印出 again=true 代表公布了，workflow 會再更新一次；已經是最終版、或等太久都印 again=false。
"""
import json
import sys
import time
from datetime import date

import update_all as u

EVERY = 180  # 幾秒看一次
TRIES = 35  # 最多看幾次，約 105 分鐘


def is_published(day: date) -> bool:
    try:
        return not u.fetch_twse_mi_qfiis(day).empty
    except Exception as e:  # noqa: BLE001 — 還沒公布或連線失敗，下次再看
        print(f"{day} 的外資持股還沒有：{e}", file=sys.stderr)
        return False


def should_update_again(meta: dict) -> bool:
    if meta["final"]:
        return False
    day = date.fromisoformat(meta["date"])
    for _ in range(TRIES):
        if is_published(day):
            return True
        time.sleep(EVERY)
    return False


if __name__ == "__main__":
    with open(u.META_PATH, encoding="utf-8") as f:
        print(f"again={str(should_update_again(json.load(f))).lower()}")
