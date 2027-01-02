# rTMS Brain

⚡ 重複經顱磁刺激（rTMS）文獻日報 — 每日自動更新

## 關於

本計畫每日自動從 PubMed 抓取最新的 rTMS 相關文獻，透過 NVIDIA NIM（主要模型：`nvidia/nemotron-3-super-120b-a12b`；備用模型：`nvidia/nemotron-3-nano-30b-a3b`）進行摘要、分類與 PICO 分析，生成精美的 HTML 日報頁面，部署於 GitHub Pages。

## 涵蓋範圍

- **期刊**：Brain Stimulation、Clinical Neurophysiology、Neuromodulation 等 20 本 Q1-Q2 期刊
- **疾病關鍵字**：憂鬱症、耳鳴、失眠、慢性疼痛、纖維肌痛症、神經病理性疼痛、偏頭痛、中風復健、焦慮症、PTSD、強迫症、暈眩等
- **核心技術詞**：rTMS、theta burst stimulation、iTBS、cTBS、neuromodulation、neuronavigation

## 線上閱讀

👉 [https://u8901006.github.io/rTMS-brain/](https://u8901006.github.io/rTMS-brain/)

## 架構

```
scripts/
  fetch_papers.py      # PubMed 文獻抓取
  generate_report.py   # NVIDIA NIM 分析 + HTML 生成
  generate_index.py    # 首頁索引生成
.github/workflows/
  daily-report.yml     # GitHub Actions 每日排程與提交日報
  publish-pages.yml    # 共用：驗證、上傳、等待、部署
  deploy-pages.yml     # 手動重新發布已提交的 docs（不產生日報）
  pages-tests.yml      # 發布流程回歸測試
docs/
  rtms-YYYY-MM-DD.html # 每日報告
  index.html           # 歷史報告索引
```

## 日報已生成但 Pages 發布失敗

先確認 `main` 上的 `docs/rtms-YYYY-MM-DD.html`、首頁索引與
`reported_pmids.json` 已提交。如果是 artifact/Pages 問題，不要重跑
每日報告產生器（會重新查詢文獻並修改 PMID 紀錄）。

到 Actions → **Deploy GitHub Pages** → **Run workflow**，選擇 `main`；
可輸入既有報告日期（例如 `2027-01-02`），確認該日報檔案及首頁連結存在。
此流程只發布已提交的 `docs/`，不呼叫 PubMed 或 NVIDIA API、不修改
PMID 紀錄。排程及手動發布共用同一流程：

1. 以確切的提交 SHA 驗證並上傳整份網站。
2. 使用本次 run/attempt 專屬 artifact 名稱，另一個 job 輪詢核對 artifact ID。
   REST 列表可見後等待 60 秒並再次核對；這可降低 Pages 另一個後端尚未
   看見 artifact 的機率，但無法保證服務永不延遲。
3. 共用部署鎖；若 `main` 已前進、artifact 不符或逾期就停止。
   若 Pages 仍因 artifact 查找失敗，可重跑失敗的**部署 job**（有效期內），
   或使用手動重新發布流程，不重跑文獻產生 job。
4. 檢查 Pages 部署結果、公開當日日報及索引。手動重發並不代表下次正式排程已驗證。

本地回歸測試：`python -m unittest discover -s tests -v`。

## 技術棧

- PubMed E-utilities API（文獻來源）
- NVIDIA NIM Nemotron 3（主要模型：`nvidia/nemotron-3-super-120b-a12b`；備用模型：`nvidia/nemotron-3-nano-30b-a3b`）
- GitHub Actions（自動化排程，每日台北時間 04:00）
- GitHub Pages（靜態網站部署）

## 授權

學術研究用途，歡迎自由使用。
