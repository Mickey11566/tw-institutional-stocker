# -*- coding: utf-8 -*-
"""Update broker branch trading data and export statistics.

每日更新券商分點交易數據，從富邦 e-Broker 網站抓取主力進出資料。
此腳本可獨立執行或由 GitHub Actions 調用。

功能：
1. 抓取熱門股票的券商分點買賣超數據
2. 統計各券商分點的績效（勝率、累計獲利）
3. 匯出 JSON 供前端顯示

使用：
  python update_broker.py         # 抓取熱門 20 支股票
  python update_broker.py --top50 # 抓取前 50 支熱門股
  python update_broker.py --all   # 抓取所有上市櫃股票 (很慢)
"""

import argparse
import os
import json
import time
from datetime import date, datetime, timedelta
from typing import Optional

import pandas as pd

# 數據目錄
DATA_DIR = "data"
BROKER_DATA_DIR = os.path.join(DATA_DIR, "broker")
DOCS_DIR = os.path.join("docs", "data")

# 熱門股票清單（預設抓取）
HOT_STOCKS = [
    # 權值股
    "2330",  # 台積電
    "2317",  # 鴻海
    "2454",  # 聯發科
    "2308",  # 台達電
    "2382",  # 廣達
    "2891",  # 中信金
    "2881",  # 富邦金
    "2882",  # 國泰金
    "2303",  # 聯電
    "3711",  # 日月光投控
    # 熱門股
    "2603",  # 長榮
    "2609",  # 陽明
    "2615",  # 萬海
    "2618",  # 長榮航
    "3037",  # 欣興
    "2345",  # 智邦
    "3006",  # 晶豪科
    "2379",  # 瑞昱
    "3034",  # 聯詠
    "2412",  # 中華電
]

# 目標追蹤券商（部分匹配）
TARGET_BROKERS = [
    "凱基",
    "美林",
    "摩根",
    "高盛",
    "瑞銀",
    "野村",
    "大和",
    "麥格理",
    "元大",
    "富邦",
]


RANK_DAYS = 20  # 網頁最長的主力排行是 20 日，這段時間缺的都要補齊
MAX_FAILS = 10  # 連續這麼多檔都抓不到就先停，不要拖到晚上的更新


def get_latest_trade_date() -> str:
    """最近一個「官方已公布資料」的交易日（來自 twse_flows.csv）。

    分點資料的日期戳記必須用成交日而非爬取日——凌晨/早盤爬到的是前一交易日
    的盤後資料，用 date.today() 會整批往後錯一天，與券商軟體對不上。
    """
    path = os.path.join(DATA_DIR, "twse_flows.csv")
    try:
        df = pd.read_csv(path, usecols=["date"])
        return str(df["date"].max())
    except Exception:  # noqa: BLE001 — 保底退回今天
        return date.today().isoformat()


def page_trade_date(trades: pd.DataFrame, today: Optional[date] = None) -> str:
    """分點頁面上寫的成交日（例如 "12/23"），補上年份。讀不到才用官方最新的交易日。

    分點 15:00 後就換成當天的，三大法人要到 16:00 後才有；只看法人的日期，中間那段時間會把
    當天的分點標成前一天，還把前一天的蓋掉（2026-11-27、12-04 都發生過）。
    """
    texts = trades["date"].dropna().astype(str)
    texts = texts[texts.str.match(r"^\d{1,2}/\d{1,2}$")]
    if texts.empty:
        return get_latest_trade_date()
    month, day = map(int, texts.mode().iloc[0].split("/"))
    today = today or date.today()
    year = today.year if (month, day) <= (today.month, today.day) else today.year - 1  # 跨年：1 月初看到 12/31
    return date(year, month, day).isoformat()


def get_active_codes(cap: int = 150) -> list[str]:
    """熱門股 + 近 20 日法人買賣超榜上的活躍股（各榜前 30），去重、上限 cap 檔。

    讓「主力(分點)」的覆蓋範圍跟著法人動能走，而不是只有固定 20 檔。
    """
    codes = list(HOT_STOCKS)
    ranking_files = (
        "top_three_inst_net_20_up.json", "top_three_inst_net_20_down.json",
        "top_foreign_change_20_up.json", "top_foreign_change_20_down.json",
        "top_trust_change_20_up.json", "top_trust_change_20_down.json",
        "top_dealer_change_20_up.json", "top_dealer_change_20_down.json",
    )
    for fname in ranking_files:
        path = os.path.join(DOCS_DIR, fname)
        try:
            with open(path, encoding="utf-8") as f:
                recs = json.load(f)[:30]
        except Exception:  # noqa: BLE001 — 檔案缺漏就跳過
            continue
        for r in recs:
            c = str(r.get("code", ""))
            if c.isdigit() and len(c) == 4:  # 富邦 zco 頁面以 4 碼個股為主
                codes.append(c)

    seen: set[str] = set()
    out = []
    for c in codes:
        if c not in seen:
            seen.add(c)
            out.append(c)
        if len(out) >= cap:
            break
    return out


def get_all_stock_codes(limit: Optional[int] = None) -> list[str]:
    """
    從現有的 flows CSV 中取得所有股票代碼
    
    Args:
        limit: 限制數量，None 表示全部
    
    Returns:
        股票代碼清單
    """
    codes = set()
    
    for csv_file in ["twse_flows.csv", "tpex_flows.csv"]:
        csv_path = os.path.join(DATA_DIR, csv_file)
        if os.path.exists(csv_path):
            try:
                df = pd.read_csv(csv_path)
                if "code" in df.columns:
                    codes.update(df["code"].astype(str).unique())
            except Exception as e:
                print(f"Warning: Could not read {csv_file}: {e}")
    
    # 排序並過濾只保留純數字代碼（排除權證等）
    valid_codes = [c for c in codes if c.isdigit() and len(c) == 4]
    valid_codes.sort()
    
    if limit:
        return valid_codes[:limit]
    return valid_codes


def ensure_dirs():
    """確保必要目錄存在"""
    os.makedirs(BROKER_DATA_DIR, exist_ok=True)
    os.makedirs(DOCS_DIR, exist_ok=True)



def fetch_all_broker_data(todo: list[tuple[str, Optional[str]]], delay: float = 1.5) -> pd.DataFrame:
    """
    抓取多支股票的券商分點數據
    
    Args:
        todo: （股票代碼, 成交日）清單，成交日 None＝最新一天
        delay: 每次請求間隔（秒）
    
    Returns:
        合併的 DataFrame；抓不到的跳過，由 backfill_missing 補
    """
    from fetch_broker_data import fetch_broker_trading, close_browser
    
    all_data = []
    fails = 0
    
    for i, (code, day) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] Fetching broker data for {code} {day or ''}...")
        try:
            df = fetch_broker_trading(code, on_date=day)
            fails = 0
            if not df.empty:
                all_data.append(df.assign(full_date=day))
                print(f"  -> Got {len(df)} records")
            else:
                print(f"  -> No data")
        except Exception as e:
            print(f"  -> Error: {e}")
            fails += 1
            if fails >= MAX_FAILS:
                print(f"::warning::分點網站連續 {fails} 檔沒有回應，先停，下次更新再補")
                break
        
        if i < len(todo):
            time.sleep(delay)
    
    close_browser()
    
    if all_data:
        return pd.concat(all_data, ignore_index=True)
    return pd.DataFrame()


def filter_target_brokers(df: pd.DataFrame) -> pd.DataFrame:
    """過濾出目標券商的交易"""
    if df.empty:
        return df
    
    mask = df["broker_name"].apply(
        lambda x: any(target in str(x) for target in TARGET_BROKERS)
    )
    return df[mask].copy()


def aggregate_broker_stats(df: pd.DataFrame) -> pd.DataFrame:
    """
    彙總券商分點統計
    
    Returns:
        DataFrame with columns:
            - broker_name: 券商名稱
            - total_net_vol: 總買賣超張數
            - buy_count: 買超次數
            - sell_count: 賣超次數
            - stocks_traded: 交易股票數
            - avg_net_vol: 平均買賣超
    """
    if df.empty:
        return pd.DataFrame()
    
    stats = df.groupby("broker_name").agg({
        "net_vol": ["sum", "mean"],
        "side": lambda x: (x == "buy").sum(),
        "stock_code": "nunique"
    })
    
    stats.columns = ["total_net_vol", "avg_net_vol", "buy_count", "stocks_traded"]
    stats = stats.reset_index()
    stats["sell_count"] = df.groupby("broker_name").apply(
        lambda x: (x["side"] == "sell").sum(), include_groups=False
    ).values
    
    # 排序：按絕對買賣超量
    stats["abs_net_vol"] = stats["total_net_vol"].abs()
    stats = stats.sort_values("abs_net_vol", ascending=False)
    stats = stats.drop(columns=["abs_net_vol"])
    
    return stats


def aggregate_stock_broker_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """
    建立股票-券商矩陣，顯示每支股票各券商的買賣超
    
    Returns:
        Pivot table: rows=stock_code, columns=broker_name, values=net_vol
    """
    if df.empty:
        return pd.DataFrame()
    
    # 只取目標券商
    target_df = filter_target_brokers(df)
    if target_df.empty:
        return pd.DataFrame()
    
    pivot = target_df.pivot_table(
        index="stock_code",
        columns="broker_name",
        values="net_vol",
        aggfunc="sum",
        fill_value=0
    )
    
    return pivot


def export_broker_ranking(df: pd.DataFrame, output_path: str):
    """匯出券商排名 JSON"""
    if df.empty:
        return
    
    result = {
        "updated": datetime.now().isoformat(),
        "data": df.to_dict(orient="records")
    }
    
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    
    print(f"Saved broker ranking to {output_path}")


def export_broker_trades(df: pd.DataFrame, output_path: str):
    """匯出今日分點交易明細 JSON"""
    if df.empty:
        return
    
    # 轉換為可序列化格式
    records = df.to_dict(orient="records")
    
    result = {
        "updated": datetime.now().isoformat(),
        "count": len(records),
        "data": records
    }
    
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    
    print(f"Saved {len(records)} trades to {output_path}")


def export_target_broker_trades(df: pd.DataFrame, output_path: str):
    """匯出目標券商交易 JSON"""
    target_df = filter_target_brokers(df)
    if target_df.empty:
        print("No target broker trades found")
        return
    
    # 按券商和股票分組
    grouped = target_df.groupby("broker_name").apply(
        lambda g: g[["stock_code", "net_vol", "side", "pct", "rank"]].to_dict(orient="records"),
        include_groups=False
    ).to_dict()
    
    result = {
        "updated": datetime.now().isoformat(),
        "brokers": grouped
    }
    
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    
    print(f"Saved target broker trades to {output_path}")


def export_main_force_latest(df: pd.DataFrame, output_path: str):
    """匯出個股「主力買賣超」彙總 JSON。

    主力 = 該股當日前 15 大買超分點 + 前 15 大賣超分點的買賣超合計（張）。
    正值表示主力群整體站買方。供前端與下游 fetch_main_force_latest() 使用。
    """
    if df.empty:
        return

    rows = []
    for code, g in df.groupby("stock_code"):
        buy_lots = int(g.loc[g["net_vol"] > 0, "net_vol"].sum())
        sell_lots = int(g.loc[g["net_vol"] < 0, "net_vol"].sum())
        rows.append(
            {
                "code": str(code),
                "main_net_lots": buy_lots + sell_lots,
                "buy_lots": buy_lots,
                "sell_lots": sell_lots,
                "n_brokers": int(g["broker_name"].nunique()),
            }
        )

    rows.sort(key=lambda r: r["main_net_lots"], reverse=True)
    result = {
        "updated": datetime.now().isoformat(),
        "date": page_trade_date(df),
        "data": rows,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Saved main force summary ({len(rows)} stocks) to {output_path}")


def _load_stock_names() -> dict:
    """code -> (name, market)，取自全市場快照（同 repo 內產出）。"""
    path = os.path.join(DOCS_DIR, "stock_three_inst_latest.json")
    try:
        with open(path, encoding="utf-8") as f:
            snap = json.load(f)
        return {r["code"]: (r.get("name", ""), r.get("market", "")) for r in snap}
    except Exception:  # noqa: BLE001
        return {}


def _official_trade_dates() -> list[str]:
    """官方已公布資料的交易日（twse_flows.csv），新到舊。讀不到回傳空 list。"""
    path = os.path.join(DATA_DIR, "twse_flows.csv")
    try:
        d = pd.read_csv(path, usecols=["date"])["date"].astype(str)
        return sorted(d.unique(), reverse=True)
    except Exception:  # noqa: BLE001
        return []


def _window_dates(broker_dates: list[str], official: list[str], w: int) -> list[str]:
    """最新分點資料日往回 w 個官方交易日（新到舊）。

    官方日曆讀不到、或最新分點日不在官方日曆內時，退回舊行為（分點歷史的最近 w 個日期）。
    """
    if not broker_dates:
        return []
    anchor = broker_dates[0]
    if anchor not in official:
        return list(broker_dates[:w])
    return [d for d in official if d <= anchor][:w]


def export_main_force_rankings(history_df: pd.DataFrame, output_path: str):
    """主力(分點) N 日累計買賣超排名，N ∈ {3,5,10,20}。

    主力 = 各股每日前 15 大買超 + 前 15 大賣超分點的買賣超合計（張）。
    僅涵蓋爬取清單（熱門股 + 法人榜活躍股），非全市場——record 帶 coverage 說明。
    """
    if history_df.empty:
        return
    df = history_df.copy()
    df["full_date"] = df["full_date"].astype(str)
    dates = sorted(df["full_date"].unique(), reverse=True)
    names = _load_stock_names()
    official = _official_trade_dates()

    windows_out = {}
    window_meta = {}
    for w in (3, 5, 10, 20):
        # 視窗 = 最新分點資料日往回 w 個「官方交易日」（twse_flows.csv）。
        # 不可用 dates[:w]：分點歷史若有斷層（例如 2026-10-15~10-30 workflow 被停用），
        # dates[:w] 會把斷層前的舊日子拼進來，3 日榜實際橫跨兩週卻仍標「3 日」。
        # 分點資料是每日快照、事後無法回補，所以缺的日子只能如實標出。
        window = _window_dates(dates, official, w)
        recent = set(window)
        missing = sorted(set(window) - set(dates))
        window_meta[str(w)] = {"dates": sorted(window), "missing": missing}
        sub = df[df["full_date"].isin(recent)]
        if sub.empty:
            continue
        agg = sub.groupby("stock_code").agg(
            net_lots=("net_vol", "sum"),
            n_brokers=("broker_name", "nunique"),
            days=("full_date", "nunique"),
        ).reset_index()
        recs = []
        for _, r in agg.iterrows():
            code = str(r["stock_code"])
            name, market = names.get(code, ("", ""))
            recs.append({
                "code": code,
                "name": name,
                "market": market,
                "net_lots": int(r["net_lots"]),
                "n_brokers": int(r["n_brokers"]),
                "days": int(r["days"]),
            })
        recs.sort(key=lambda x: x["net_lots"], reverse=True)
        windows_out[str(w)] = recs

    result = {
        "updated": datetime.now().isoformat(),
        "date": dates[0] if dates else "",
        "coverage": int(df["stock_code"].nunique()),
        "note": "主力=每日前15大買超+前15大賣超分點合計(張)；僅涵蓋爬取清單(熱門股+法人榜活躍股)",
        "windows": windows_out,
        "window_meta": window_meta,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Saved main force rankings ({df['stock_code'].nunique()} stocks, "
          f"{len(dates)} days) to {output_path}")


def load_history(path: str) -> pd.DataFrame:
    """讀分點歷史。代號當文字並補滿 4 碼：2026-12-22 以前把 0050 存成 50，會和新抓的 0050 變成兩檔、重複計算。"""
    history = pd.read_csv(path, dtype={"stock_code": str, "broker_id": str})
    history["stock_code"] = history["stock_code"].str.zfill(4)
    return history.drop_duplicates(["full_date", "stock_code", "side", "rank"], keep="last")


def build_broker_history(new_trades: pd.DataFrame, history_path: str,
                         trade_date: Optional[str] = None) -> pd.DataFrame:
    """
    累積券商歷史交易數據
    
    Args:
        new_trades: 今日新交易數據
        history_path: 歷史數據 CSV 路徑
    
    Returns:
        合併後的歷史數據
    """
    # 以頁面上寫的「成交日」標記，非爬取日；有幾檔還停在前一天的不收，免得混到兩天的資料
    trade_date = trade_date or page_trade_date(new_trades)
    month_day = new_trades["date"].astype(str).str.replace(r"\b(\d)\b", r"0\1", regex=True)  # 1/5 → 01/05
    new_trades = new_trades[month_day == trade_date[5:].replace("-", "/")].copy()
    new_trades["full_date"] = trade_date

    # 載入歷史數據
    if os.path.exists(history_path):
        history = load_history(history_path)
        # 同一天重抓時，只換掉這次有抓到的股票；沒抓到的留著原本的
        fetched_again = (history["full_date"] == trade_date) & history["stock_code"].isin(new_trades["stock_code"])
        history = history[~fetched_again]
        # 合併
        combined = pd.concat([history, new_trades], ignore_index=True)
    else:
        combined = new_trades
    
    # 只保留最近 60 天
    if "full_date" in combined.columns:
        combined["full_date"] = pd.to_datetime(combined["full_date"])
        cutoff = datetime.now() - timedelta(days=60)
        combined = combined[combined["full_date"] >= cutoff]
        combined["full_date"] = combined["full_date"].dt.strftime("%Y-%m-%d")
    
    # 儲存；照日期、代號排，補了舊的日子順序也不會亂
    combined = combined.sort_values(["full_date", "stock_code", "side", "rank"], ignore_index=True)
    combined.to_csv(history_path, index=False, encoding="utf-8-sig")
    
    return combined


def export_broker_trends(history_df: pd.DataFrame, output_path: str):
    """
    匯出券商買賣超趨勢數據供前端繪圖
    
    生成格式：
    {
        "updated": "...",
        "brokers": {
            "摩根大通": [
                {"date": "2024-12-01", "net_vol": 1234, "cumulative": 5678},
                ...
            ]
        }
    }
    """
    if history_df.empty:
        return
    
    # 只處理目標券商
    target_df = filter_target_brokers(history_df)
    if target_df.empty:
        print("No target broker history found")
        return
    
    # 按券商和日期彙總
    daily = target_df.groupby(["broker_name", "full_date"]).agg({
        "net_vol": "sum"
    }).reset_index()
    
    daily = daily.sort_values(["broker_name", "full_date"])
    
    # 計算累計買賣超
    brokers_data = {}
    for broker_name in daily["broker_name"].unique():
        broker_df = daily[daily["broker_name"] == broker_name].copy()
        broker_df = broker_df.sort_values("full_date")
        broker_df["cumulative"] = broker_df["net_vol"].cumsum()
        
        brokers_data[broker_name] = broker_df[["full_date", "net_vol", "cumulative"]].rename(
            columns={"full_date": "date"}
        ).to_dict(orient="records")
    
    result = {
        "updated": datetime.now().isoformat(),
        "brokers": brokers_data
    }
    
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    
    print(f"Saved broker trends to {output_path}")




def find_missing(history: pd.DataFrame, official: list[str], stock_codes: list[str]) -> list[tuple[str, str]]:
    """最近 RANK_DAYS 個交易日裡還沒有資料的（股票代碼, 成交日），新的日子排前面。"""
    have = set(zip(history["stock_code"], history["full_date"]))
    newest = max(history["full_date"])
    days = [d for d in official if d <= newest][:RANK_DAYS]
    return [(c, d) for d in days for c in stock_codes if (c, d) not in have]


def backfill_missing(history_path: str, history: pd.DataFrame, stock_codes: list[str],
                     delay: float, limit: int) -> pd.DataFrame:
    """把缺的補上：這次沒回應的、以前整天沒抓到的、最近才變熱門的股票。回傳補好的歷史。

    來源可以指定成交日查，頁面日期對不上就當作沒有資料。網頁只列每天都有資料的股票，缺一天就整檔不見。
    """
    todo = find_missing(history, _official_trade_dates(), stock_codes)
    if not todo or limit <= 0:
        return history
    print(f"\n[BACKFILL] 最近 {RANK_DAYS} 天缺 {len(todo)} 筆，這次補 {min(len(todo), limit)} 筆")
    found = fetch_all_broker_data(todo[:limit], delay)
    if not found.empty:
        for day, trades in found.groupby("full_date"):
            history = build_broker_history(trades, history_path, trade_date=day)
    left = find_missing(history, _official_trade_dates()[:1], stock_codes)
    if left:
        print(f"::warning::最新一天還有 {len(left)} 檔沒有分點資料：{'、'.join(c for c, _ in left)}")
    return history


def main():
    """主程式"""
    parser = argparse.ArgumentParser(description="更新券商分點交易數據")
    parser.add_argument("--all", action="store_true", help="抓取所有上市櫃股票（約 1700+，需數小時）")
    parser.add_argument("--active", action="store_true",
                        help="抓取熱門股 + 法人榜活躍股（約 100~150 檔，每日更新建議模式）")
    parser.add_argument("--top50", action="store_true", help="抓取前 50 支熱門股")
    parser.add_argument("--top100", action="store_true", help="抓取前 100 支熱門股")
    parser.add_argument("--delay", type=float, default=1.5, help="每次請求間隔秒數（預設 1.5）")
    parser.add_argument("--backfill", type=int, default=600, help="最多補幾筆以前缺的（0 = 不補）")
    args = parser.parse_args()
    
    print("=" * 60)
    print("Update Broker Trading Data")
    print(f"Time: {datetime.now().isoformat()}")
    print("=" * 60)
    
    ensure_dirs()
    
    # 決定要抓取的股票清單
    if args.all:
        stock_codes = get_all_stock_codes()
        print(f"\n[MODE] Full crawl: {len(stock_codes)} stocks")
    elif args.active:
        stock_codes = get_active_codes()
        print(f"\n[MODE] Active stocks (hot + 法人榜): {len(stock_codes)} stocks")
    elif args.top100:
        stock_codes = get_all_stock_codes(limit=100)
        print(f"\n[MODE] Top 100 stocks")
    elif args.top50:
        stock_codes = get_all_stock_codes(limit=50)
        print(f"\n[MODE] Top 50 stocks")
    else:
        stock_codes = HOT_STOCKS
        print(f"\n[MODE] Hot stocks: {len(stock_codes)} stocks")
    
    # 1. 抓取分點數據
    print(f"\nFetching broker data for {len(stock_codes)} stocks...")
    all_trades = fetch_all_broker_data([(code, None) for code in stock_codes], delay=args.delay)
    
    if all_trades.empty:
        print("[WARN] No broker trades fetched, aborting.")
        return
    
    print(f"\nTotal records fetched: {len(all_trades)}")
    
    # 2. 先併進歷史、把缺的補上；下面每一份都用併好的這一天，少抓幾檔也不會蓋掉原本的
    trade_date = page_trade_date(all_trades)
    history_path = os.path.join(BROKER_DATA_DIR, "broker_history.csv")
    history_df = build_broker_history(all_trades, history_path, trade_date)
    history_df = backfill_missing(history_path, history_df, stock_codes, args.delay, args.backfill)
    print(f"Broker history: {len(history_df)} records from {history_df['full_date'].nunique()} days")
    all_trades = history_df[history_df["full_date"] == trade_date].drop(columns="full_date")
    
    # 儲存原始數據到 CSV；檔名用頁面上的成交日，休市日抓到的是前一天的，才不會多存一份
    csv_path = os.path.join(BROKER_DATA_DIR, f"broker_trades_{trade_date}.csv")
    all_trades.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"Saved raw data to {csv_path}")
    
    # 3. 統計券商排名
    broker_stats = aggregate_broker_stats(all_trades)
    print(f"\nBroker stats: {len(broker_stats)} brokers")
    
    # 4. 匯出 JSON 供前端使用
    # 4.1 券商排名
    ranking_path = os.path.join(DOCS_DIR, "broker_ranking.json")
    export_broker_ranking(broker_stats, ranking_path)
    
    # 4.2 今日交易明細
    trades_path = os.path.join(DOCS_DIR, "broker_trades_latest.json")
    export_broker_trades(all_trades, trades_path)
    
    # 4.3 目標券商交易
    target_path = os.path.join(DOCS_DIR, "target_broker_trades.json")
    export_target_broker_trades(all_trades, target_path)

    # 4.3b 個股主力買賣超彙總
    main_force_path = os.path.join(DOCS_DIR, "main_force_latest.json")
    export_main_force_latest(all_trades, main_force_path)
    
    # 4.5 匯出券商趨勢數據
    trends_path = os.path.join(DOCS_DIR, "broker_trends.json")
    export_broker_trends(history_df, trends_path)

    # 4.6 主力(分點) 3/5/10/20 日累計買賣超排名
    mf_rank_path = os.path.join(DOCS_DIR, "main_force_rankings.json")
    export_main_force_rankings(history_df, mf_rank_path)

    
    # 5. 輸出統計摘要
    print("\n" + "=" * 60)
    print("Summary")
    print("=" * 60)
    print(f"Stocks crawled: {len(stock_codes)}")
    print(f"Total trades: {len(all_trades)}")
    print(f"Buy side: {len(all_trades[all_trades['side'] == 'buy'])}")
    print(f"Sell side: {len(all_trades[all_trades['side'] == 'sell'])}")
    print(f"Unique brokers: {all_trades['broker_name'].nunique()}")
    
    # 顯示前 10 名買超券商
    print("\nTop 10 Net Buy Brokers:")
    top_buy = broker_stats.head(10)
    for _, row in top_buy.iterrows():
        print(f"  {row['broker_name']}: {row['total_net_vol']:+,} 張")
    
    print("\n[INFO] update_broker.py completed successfully.")


if __name__ == "__main__":
    main()

