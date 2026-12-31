# tw_institutional_stocker

台股法人籌碼追蹤（上市 + 上櫃），自動每日更新。外資 / 投信 / 自營商 **分開輸出、分開檢視**，另有券商分點主力進出追蹤。

## 資料語意（重要）

| 類別 | 來源 | 性質 |
|---|---|---|
| 外資持股比率 `foreign_ratio` | TWSE MI_QFIIS / TPEX QFII | **官方數據**，可與券商軟體直接對帳 |
| 外資/投信/自營商 每日買賣超 `*_net` | TWSE T86 / TPEX 3itrade_hedge | **官方數據**（股數），可直接對帳 |
| 投信/自營商「持股比率」 `trust_ratio` / `dealer_ratio` | 模型推估 | 累計買賣超 ÷ 股本的**估計值**（官方不公布投信/自營商每日持股），僅供研究，勿與官方持股比較 |
| 三大法人合計 `three_inst_ratio` | 官方外資% + 上述估計 | 合成估計指標（舊版相容），僅供參考 |

> 2026-07 修正：修復兩個嚴重資料 bug——(1) TWSE T86 自營商買賣超因欄位子字串誤判抓成「外資自營商」（幾乎恆 0）；(2) TPEX 兩層表頭錯位導致投信/自營商淨額整批錯誤。歷史資料已全量重建，並加入「三大法人合計」逐列一致性驗證防止再犯。

## 輸出檔案（docs/data/）

排名榜視窗 w ∈ {3, 5, 10, 20}（與券商 App 慣例一致），方向 ∈ {up, down}。
**排序口徑一律為「N 日累計買賣超股數」**——官方每日數據加總，可與券商軟體逐檔對帳：

- `top_foreign_change_{w}_{up,down}.json` — 外資買賣超排名。record: `{code, name, market, net_shares, net_lots, pct_cap, ratio(官方持股%), change(持股%N日Δpp), date}`
- `top_trust_change_{w}_{up,down}.json` / `top_dealer_change_{w}_{up,down}.json` — 投信 / 自營商買賣超排名。record: `{code, name, market, net_shares, net_lots, pct_cap, change(=pct_cap), date}`
- `top_three_inst_net_{w}_{up,down}.json` — **三大法人合計買賣超**（=官方「三大法人買賣超股數」欄之累計），record 另帶 `foreign_lots/trust_lots/dealer_lots` 三類分解
- `top_three_inst_change_{w}_{up,down}.json`（w ∈ 5/20/60/120）— 舊版合成估計指標（向下相容，僅供參考）
- `timeseries/{code}.json` — 個股時序，含官方 `foreign_ratio` 與每日 `foreign_net` / `trust_net` / `dealer_net`（股）
- `stock_three_inst_latest.json` — 全市場最新快照
- `big_holders.json` — 大戶（持有超過 1,000 張）合計占幾 %、和 1／4／12 週前差多少。來源：臺灣集中保管結算所「[集保戶股權分散表](https://data.gov.tw/dataset/11452)」，依[政府資料開放授權條款第 1 版](https://data.gov.tw/license)使用。每週的原始數字存在 `data/big_holders/`（從 2026/12/24 開始，過去的抓不到）
- `broker_*.json` / `target_broker_trades.json` / `main_force_latest.json` / `main_force_rankings.json`（主力 3/5/10/20 日累計，成交日標記）— 券商分點主力（富邦 e-Broker，熱門股＋法人榜活躍股約 85 檔）。**2026/12/30 起來源網站移除，停在 12/29，不再更新**

## 結構概覽

- `update_all.py`
  - 抓取：三大法人每日買賣超（上市 T86 CSV + 上櫃 3itrade_hedge **JSON API**）、外資持股統計（MI_QFIIS + QFII）。
  - 資料品質防線：每列驗證「外資+投信+自營商 == 官方三大法人合計」，不一致即丟棄告警；欄位比對採「完全相等優先」。
  - 初版與最終版：證交所的買賣超 16:00 前先公布初版（不含鉅額交易、投信綜合帳戶），約 19:30 更新；外資持股 20:00 才公布（[時間表](https://www.twse.com.tw/zh/report-index.html)）。每次都重抓最近 3 個交易日，外資持股還沒公布時先用前一天加買賣超估。是哪一版寫在 `docs/data/meta.json` 的 `final`。
  - 不退回舊版：櫃買中心的外資持股每天 18:00、22:00 各更新一次，換版後有時還會給舊的，所以記下看過的版本，只收最新那一版（`check_version`）。最近 3 天的原始資料每次都存在 `data/recent/`，沒抓到時沿用。手動改歷史檔時，最近 3 天的要連 `data/recent/` 一起改。
  - 大檔（個股時序、四份歷史檔）一天只在 22:05 以後存一次，見 `what_to_save.py`。
  - 測試：`python -m unittest`（不會連網路）。
  - 環境變數：`TW_INST_INIT_DAYS`（首抓回溯天數，預設 60）、`TW_INST_SLEEP_TWSE` / `TW_INST_SLEEP_TPEX`（逐日抓取節流秒數）。
  - 投信/自營商持股估計支援 `data/inst_baseline.csv` 基準點校正（格式見檔內註解；無 baseline 時退化為純 cumsum）。
- `update_broker.py` / `fetch_broker_data.py` — 券商分點主力進出（Playwright 抓富邦 e-Broker）。來源已移除，每日更新不再執行。
  - 這個網站大約每 10 次有 1 次完全沒回應，所以每檔最多試 3 次；還是沒有的留著原本的資料，不會整天蓋掉。
  - 最近 20 個交易日缺的會指定日期補抓（沒回應的、最近才變熱門的股票），主力 20 日排行才不會缺一堆。
- `docs/` — 靜態前端：外資/投信/自營商/合計 排名切換（買超/賣超）、個股持股% + 每日買賣超雙圖、券商分點主力頁。
- `.github/workflows/update.yml` — 每交易日台北 18:00 主跑（初版）、20:10 換成最終版、22:10 補上櫃外資持股（`final=true`，由 TWSE 的 twse-scheduler 觸發）、22:00 補跑，自動 commit + push。

## 本地開發

```bash
pip install -r requirements.txt
python update_all.py
python build_stock_three_inst_latest.py
```

執行完後，`docs/data/` 底下會長出 json 檔，用 `python -m http.server` 打開 `docs/index.html` 即可預覽。

歷史全量重建（修 bug 或換資料源後）：

```bash
rm data/twse_flows.csv data/tpex_flows.csv
TW_INST_INIT_DAYS=300 python update_all.py   # 內建節流，約 20~30 分鐘
```
