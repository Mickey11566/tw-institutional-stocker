# -*- coding: utf-8 -*-
"""大戶持股：每檔股票持有超過 1,000 張的股東，合計占幾 %（集保結算所的開放資料，每週一份）。

來源的檔案只有最新一週，過去的抓不到，所以每週存一份在 data/big_holders/，增減拿自己存的比。
來源：https://data.gov.tw/dataset/11452（政府資料開放授權條款第 1 版，要標明出處）
"""
import csv
import io
import json
from datetime import date, timedelta
from pathlib import Path

import requests

URL = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"
SAVED = Path("data/big_holders")
NAMES = Path("docs/data/stock_three_inst_latest.json")
OUTPUT = Path("docs/data/big_holders.json")

BIG, ADJUST, TOTAL = 15, 16, 17  # 持股分級：超過 1,000 張、差異數調整、合計
WEEKS = (1, 4, 12)
MIN_STOCKS = 2000  # 上市、上櫃加興櫃約 2,800 檔
MAX_LOST = 0.02  # 比存好的上一份少超過 2%：檔案只下載到一半
MIN_HOLDERS = 50  # 減資、分割換發新股時，全部股票會暫時記在 1 個帳戶（騰雲 2026/12/24），那週不算
MAX_TOTAL_CHANGE = 0.01  # 總股數變超過 1%：增資、減資、分割，比例本來就會變，不算增減


def parse(text: str) -> tuple[date, dict[str, tuple[int, int, int]]]:
    """→ (資料日期, 代號 → (大戶股數, 大戶人數, 總股數))；只留 4 碼的個股。檔案不對就丟出錯誤。"""
    stocks: dict[str, dict[int, tuple[int, int]]] = {}
    days = set()
    code = ""
    for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        code = row["證券代號"].strip()
        days.add(row["資料日期"].strip())
        if len(code) == 4 and code.isdigit() and not code.startswith("00"):
            stocks.setdefault(code, {})[int(row["持股分級"])] = (int(row["股數"]), int(row["人數"]))
    if code <= "9999":  # 檔案照代號排，個股後面還有英文開頭的；停在個股就是沒下載完
        raise ValueError(f"最後一檔是 {code}，檔案沒下載完")
    if len(days) != 1:
        raise ValueError(f"檔案裡應該只有一個日期，實際是 {sorted(days)[:5]}")
    if len(stocks) < MIN_STOCKS:
        raise ValueError(f"只有 {len(stocks)} 檔個股，不完整")
    result = {}
    for code, levels in stocks.items():
        if set(levels) != set(range(1, TOTAL + 1)):
            raise ValueError(f"{code} 的持股分級不是 1～17")
        total, people = levels[TOTAL]
        parts = sum(shares for level, (shares, _) in levels.items() if level < ADJUST)
        if abs(parts - total) != abs(levels[ADJUST][0]):  # 差異數可能是加，也可能是減
            raise ValueError(f"{code} 各級加起來 {parts} 和合計 {total} 對不起來")
        if total and people >= MIN_HOLDERS:
            result[code] = (*levels[BIG], total)
    day = days.pop()
    return date(int(day[:4]), int(day[4:6]), int(day[6:])), result


def save(day: date, stocks: dict) -> None:
    SAVED.mkdir(parents=True, exist_ok=True)
    lines = ["code,big_shares,big_holders,total_shares"] + [f"{c},{b},{n},{t}" for c, (b, n, t) in sorted(stocks.items())]
    (SAVED / f"{day}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def load(day: date) -> dict[str, tuple[int, int, int]]:
    with open(SAVED / f"{day}.csv", encoding="utf-8") as f:
        return {r["code"]: (int(r["big_shares"]), int(r["big_holders"]), int(r["total_shares"])) for r in csv.DictReader(f)}


def saved_days() -> list[date]:
    return sorted(date.fromisoformat(p.stem) for p in SAVED.glob("*.csv"))


def day_before(days: list[date], latest: date, weeks: int):
    """拿哪一份來比。1 週就是上一份（連假可能隔兩三週，網頁會寫是哪天）；4、12 週找最接近的，差超過 7 天就當作沒有。"""
    if weeks == 1:
        return days[-1] if days else None
    target = latest - timedelta(weeks=weeks)
    near = [d for d in days if abs((d - target).days) <= 7]
    return min(near, key=lambda d: abs((d - target).days)) if near else None


def build(names: list[dict]) -> dict:
    days = saved_days()
    latest = days[-1]
    now = load(latest)
    since = {n: day_before(days[:-1], latest, n) for n in WEEKS}
    old = {n: load(d) for n, d in since.items() if d}
    rows = []
    for stock in names:
        code = stock["code"]
        if code not in now:
            continue
        big, holders, total = now[code]
        row = {"code": code, "name": stock["name"], "market": stock["market"], "ratio": round(big / total * 100, 2), "holders": holders}
        for n, before in old.items():
            if code in before and abs(total / before[code][2] - 1) <= MAX_TOTAL_CHANGE:
                row[f"change_{n}"] = round((big / total - before[code][0] / before[code][2]) * 100, 2)
        rows.append(row)
    return {"date": str(latest), "since": {str(n): str(d) for n, d in since.items() if d}, "rows": rows}


def main() -> None:
    error = ""
    try:
        res = requests.get(URL, timeout=60)
        res.raise_for_status()
        day, stocks = parse(res.content.decode("utf-8"))
        days = saved_days()
        if days and day < days[-1]:
            raise ValueError(f"拿到 {day} 的舊檔，已經存到 {days[-1]}")
        if days and len(stocks) < len(load(days[-1])) * (1 - MAX_LOST):
            raise ValueError(f"只有 {len(stocks)} 檔，比上一份少太多，檔案可能不完整")
        save(day, stocks)
        print(f"大戶持股 {day}：{len(stocks)} 檔")
    except requests.RequestException as e:
        print(f"::warning::大戶持股這次連不上，下次再抓：{e}")
    except Exception as e:  # noqa: BLE001 — 檔案壞掉的樣子很多種，都不能讓法人的更新跟著失敗
        # 先用存好的；原因寫進輸出檔，TWSE 早上的檢查會寄信（過去的週抓不到，要早點知道）
        error = f"{type(e).__name__} {e}"
        print(f"::warning::大戶持股這次沒更新：{error}")
    if saved_days():
        result = build(json.loads(NAMES.read_text(encoding="utf-8")))
        OUTPUT.write_text(json.dumps({**result, **({"error": error} if error else {})}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
