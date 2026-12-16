# PC Sentinel 手動測試結果

## Phase 3：Raw Input 與前景視窗

- 日期：2026-12-17（Asia/Taipei）
- 程式：`phase3_probe.py`（只監聽並寫入 log／`activity_log`，**未開啟攝影機**）
- 環境：Windows 11、Python 3.14.7；以 Medium Integrity 的一般使用者權限執行

### 結果

- [x] 能偵測滑鼠移動：1,364 次
- [x] 能偵測滑鼠點擊（任一按鈕按下）：6 次
- [x] 能偵測鍵盤按下：33 次（只統計次數）
- [x] 不記錄按鍵內容、掃描碼、滑鼠座標或按鈕明細；probe log 只有輸入種類的每秒彙總
- [x] 能記錄前景視窗：2 筆 `activity_log`（`kind=foreground_change`、`detail=phase3_probe`）
  - 00:31:09 `chrome.exe`，標題「新分頁 - Google Chrome」
  - 00:31:11 `DSH Tauri.exe`，標題「DSH Tauri」
- [x] 視窗標題沒有寫入 `phase3_probe.log`，只寫入 `activity_log`
- [ ] 滑鼠滾輪：本次手動操作未觀察到滾輪事件（`mouse_wheel=0`）；滾輪分類由單元測試涵蓋

### 統計

- `WM_INPUT` 訊息：1,442 次
- 有效輸入回報：1,403 次（移動 1,364、點擊 6、鍵盤按下 33）
- 同一則 `WM_INPUT` 可能包含多種有效輸入，也可能只有按鍵放開等無效輸入，因此兩個數字不同。

### 環境注意事項

測試時發現 DSH 把工作區標成 Low Mandatory Level，從 DSH 直接啟動
`.venv\Scripts\python.exe` 會得到 Low Integrity 權杖，Windows 不會送達
`WM_INPUT`，且無法寫入 `%LOCALAPPDATA%`。改用同版本 Python 3.14.7 的系統
解譯器（Medium Integrity）後，Raw Input 與正式 AppData 路徑都正常。

這是 DSH 沙箱對程序完整性的限制，不是 Raw Input 解析程式的錯誤；正式從
一般桌面啟動時應使用一般使用者權限。
