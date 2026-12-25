# -*- coding: utf-8 -*-
"""決定這次要存哪些檔案，給 GitHub Actions 用。印出 all（全部）或 light（不含大檔）。

個股時序和四份歷史檔共 300MB，每存一次專案就長大幾十 MB（2026/12 已經 2.6GB），
所以一天只存一次，等到 22:05 以後：上櫃外資持股 22:00 還會更新一次。
其他次不存也沒關係，最近幾天的原始資料在 data/recent，下次執行會先放回來。
"""
import json
import subprocess
from pathlib import Path

META = "docs/data/meta.json"
SAVED = Path("docs/data/heavy_saved.txt")  # 大檔存到哪一天


def decide(new: dict, old: dict, saved: str) -> str:
    if new["date"] < old.get("date", ""):
        raise SystemExit(f"::error::這次只抓到 {new['date']}，比已經存的 {old['date']} 舊，不存，避免網頁退回前一天")
    all_out = new["final"] and new["updated_at"] >= f"{new['date']}T22:05"  # 最晚公布的也有了
    return "all" if all_out and new["date"] != saved else "light"


def main():
    new = json.loads(Path(META).read_text(encoding="utf-8"))
    shown = subprocess.run(["git", "show", f"HEAD:{META}"], capture_output=True)
    old = json.loads(shown.stdout.decode("utf-8")) if shown.returncode == 0 else {}
    mode = decide(new, old, SAVED.read_text().strip() if SAVED.exists() else "")
    if mode == "all":
        SAVED.write_text(new["date"] + "\n")
    print(mode)


if __name__ == "__main__":
    main()
