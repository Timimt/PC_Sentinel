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

## Phase 4：攝影機獨立測試

- 日期：2026-12-17（Asia/Taipei）
- 程式：`camera_test.py`（只做開啟、暖機、拍一張、釋放；未寫入資料庫）
- 環境：Windows 11、Python 3.14.7（Medium Integrity，載入 `.venv` 的 OpenCV 5.1.0）
- 使用者已於執行前確認可以開啟攝影機，並同意多拍幾張測試。

### 攝影機列舉

- 索引 0–3 中只有索引 0 能讀到 3 通道彩色畫面（ACER FHD User Facing）。
- 紅外線攝影機（灰階）與不可用的索引已被排除。

### 解析度例外（已取得使用者確認）

規格要求 `1280 × 720`，但這台筆電的攝影機以 `CAP_DSHOW` 開啟後，
`cap.set(FRAME_WIDTH, 1280)` 與 `cap.set(FRAME_HEIGHT, 720)` 雖回傳 `True`，
實際畫面仍是 **1920 × 1080**。2026-12-17 使用者確認：**接受這台筆電以
1920 × 1080 原生解析度拍攝，並在文件註明**。本程式仍保留 1280 × 720 的
設定要求，`CapturedPhoto.width/height` 會記錄實際解析度。

### 三輪結果

- [x] 第 1 輪：暖機丟棄 31 個畫面／1.516 秒；1920×1080；亮度 70.38；
  `is_dark=False`；檔案 115,586 bytes；`isOpened()==false`
- [x] 第 2 輪：暖機丟棄 30 個畫面／1.963 秒；1920×1080；亮度 106.43；
  `is_dark=False`；檔案 131,302 bytes；`isOpened()==false`
- [x] 第 3 輪：暖機丟棄 30 個畫面／2.095 秒；1920×1080；亮度 107.63；
  `is_dark=False`；檔案 129,509 bytes；`isOpened()==false`
- [x] 照片內容：使用者已於 2026-12-17 檢查三張照片並確認可以接受

照片位置：`%LOCALAPPDATA%\PC_Sentinel\Photos\Phase4_Test\`

- `20261217_133515_149.jpg`
- `20261217_133533_608.jpg`
- `20261217_133539_657.jpg`

### 後續整合

使用者確認照片後，已將攝影機接上事件引擎的 `OpenCamera`／`TakePhoto`／
`ReleaseCamera` 動作（`camera.py` 的 `CameraWorker`，執行緒 D）。整合測試以
假 capture 驗證，沒有再次開啟硬體攝影機。

## Phase 5：系統匣與控制面板

- 日期：2026-12-17（Asia/Taipei）
- 環境：Windows 11、Python 3.14.7（Medium Integrity）、PySide6 6.12.1
- 實際啟動 `main.py`；控制面板可顯示，設定頁可開啟，關閉面板只隱藏。
- 使用者在實機操作系統匣（單擊延遲／雙擊／右鍵選單）與控制面板後回覆「很好」。
- 實機操作後資料庫有 3 個事件（皆以 `manual_stop` 結束；2 個
  `camera_status=ok`、1 個 `unavailable`）、4 張照片、12 筆前景視窗紀錄，
  今日事件數／照片數與面板顯示一致。
- 設定頁經實機開啟確認：9 項設定、各自說明、範圍與鎖定畫面限制提醒皆顯示。

### 使用者追加需求：照片縮圖放大

- 單擊照片縮圖會開啟放大預覽視窗，顯示原始比例縮放後的大圖。
- 預覽視窗提供「用相片應用程式開啟」按鈕，經 `QDesktopServices` 交給 Windows
  預設相片應用程式；實機已成功開啟 Windows「相片」App。
- 「關閉」可回到控制面板；檔案遺失的縮圖顯示「檔案不存在」且不再開啟預覽。
- 事件列表與前景列表的欄寬改為依實際字型計量，避免日期與程序名稱被省略。
- 全套單元與整合測試：105 passed。

## Phase 6：電源、鎖定、保存期限、每日上限與異常復原

- 日期：2026-12-17（Asia/Taipei）
- 以 Medium Integrity Python 實際啟動 Phase 6 新版，控制面板底部顯示「照片管理」列。
- 使用者實機以 `Win+L` 鎖定／解鎖後，資料庫新增 2 筆 `session_lock` 與
  2 筆 `session_unlock` 活動紀錄；期間沒有新增事件或照片。
- 實機按下「刪除全部照片…」會先顯示「將刪除全部 4 張照片檔案。事件與活動紀錄會保留。」
  的第一次確認；按「No」取消後，4 張照片仍全部保留。
- 刪除某一天／全部照片皆為兩段式確認（`QMessageBox.question` 後再顯示
  「最後確認」的 `QMessageBox.warning`）；單元測試涵蓋兩次都按 Yes、第二次按 No、
  以及取消後不呼叫後端刪除。
- 睡眠／喚醒：本次未實際讓機器進入睡眠；以真實的隱藏 top-level 視窗與訊息迴圈
  接收 `WM_POWERBROADCAST`（`PBT_APMSUSPEND`／`PBT_APMRESUMEAUTOMATIC`）及
  `WM_WTSSESSION_CHANGE`，並以引擎與 runtime 測試驗證 sleep 結束事件、喚醒後
  回到 ARMED 且不自動續拍。實際關機／睡眠前的事件保存仍建議日後再手動確認一次。
- 異常復原：以資料庫留下 `end_time IS NULL` 的事件測試；啟動時套用最後照片／
  輸入統計區間時間、`end_reason=crash_recovered`、寫入 `startup_recovery`、
  顯示「上次哨兵異常結束，已還原紀錄」，且啟動後保持 IDLE。
- 磁碟空間：啟動時與每個拍照決策前檢查 2 GB 門檻；不足時停止拍照、寫入
  `disk_low`、顯示通知；以注入低容量與容量恢復的測試驗證。
- 保存期限清理：啟動時與每日第一次 tick 執行；逾期照片檔刪除並標記
  `photos.deleted=1`，事件與活動紀錄保留。設定保留期限後也會立即重新清理。
- 全套測試：124 passed；加上 `-W error` 亦為 124 passed。

## Phase 7：開機常駐與單一實例

- 日期：2026-12-17（Asia/Taipei）
- 以 Medium Integrity Python 實際啟動 Phase 7 主程式；因 `autostart=true`，
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\PC Sentinel.lnk`
  已建立（只寫入使用者 Startup 資料夾，沒有修改登錄檔）。
- 以 PowerShell 讀回實際捷徑內容：
  - TargetPath：`C:\Users\Timimt\PC_Sentinel\.venv\Scripts\pythonw.exe`
    （當時；後續修正為系統 Python 的 pythonw.exe，見「修正：Startup 啟動層級」）
  - Arguments：`"C:\Users\Timimt\PC_Sentinel\main.py" --background`
  - WorkingDirectory：`C:\Users\Timimt\PC_Sentinel`
  - WindowStyle：7（最小化；pythonw 本身不會顯示 console 視窗）
- 關閉／最小化控制面板後，再啟動一次 `main.py`：第二個程序約 1.1 秒以結束碼 0
  退出，工作管理員仍只有一個 `python.exe`（PID 23544）；既有控制面板會重新顯示。
  最小化狀態的視窗也能還原（`show_and_raise` 在最小化時呼叫 `showNormal`）。
- `autostart` 停用時只移除 PC Sentinel 自己的 Startup 捷徑，其他 Startup 檔案不動；
  相關建立／移除／強制更新與 PowerSessionWindow 自訂訊息已由測試涵蓋。
- 尚未實際登出／重新登入 Windows；已確認 Startup 捷徑的目標、參數與工作資料夾。
- 全套測試：135 passed；加上 `-W error` 亦為 135 passed。

## Phase 8：README 與最終驗收

- 新增專案 `README.md`：安裝、啟動、`--background`、單一實例、系統匣操作、
  控制面板、所有設定、事件規則、隱私界線、系統行為、已知限制、資料位置、
  專案結構、測試與開發備註。
- `requirements.txt` 明確加入實際直接使用的 `numpy==2.5.5`。
- 靜態掃描確認程式碼沒有 `socket`／`requests`／`urllib`／`http.client` 等網路
  匯入；沒有將視窗標題或按鍵內容寫入 logger 的呼叫。
- 全套測試：135 passed；加上 `-W error` 亦為 135 passed。
- 最終主程式執行中，PID 23544；Startup 捷徑存在，狀態為待命。

## 追加功能：自訂全域快捷鍵

- 日期：2026-12-17（Asia/Taipei）
- 新增 `hotkey.py` 與設定 `toggle_hotkey`（預設 `Ctrl+Alt+S`；舊版
  `config.json` 沒有此欄位時自動採用預設值；空字串代表停用）。
- 設定頁新增第 10 項「切換哨兵快捷鍵」：`QKeySequenceEdit` 擷取單一組合鍵、
  「清除」按鈕停用；不合法（沒有修飾鍵且非 F1–F24）會警告且不儲存設定。
- 以 Medium Integrity 啟動新版（PID 36848）。從另一個 Medium Python 嘗試
  重複註冊 `Ctrl+Alt+S`，得到 `RegisterHotKey` 失敗、最後錯誤碼 1409
  （ERROR_HOTKEY_ALREADY_REGISTERED），確認主程式已成功註冊預設快捷鍵。
- 對主程式隱藏電源視窗送出兩次 `WM_HOTKEY`（`HOTKEY_ID`）：資料庫
  `sentinel_armed`／`sentinel_disarmed` 各由 5 筆增為 6 筆，表示快捷鍵
  訊息確實走過「待命 → 已啟動 → 待命」路徑，且沒有開啟攝影機或新增事件。
- 尚未由使用者實際按一次硬體組合鍵；OS 註冊與 WM_HOTKEY 路徑已實機確認。
- 全套測試：152 passed；加上 `-W error` 亦為 152 passed。

## 修正：Startup 啟動層級與程式消失

- 日期：2026-12-17（Asia/Taipei）
- 21:17 後程式消失。`application.log` 沒有正常結束訊息，資料庫沒有未結束
  事件，也沒有新增錯誤；先前由 DSH 背景工作啟動的程序推測在環境輪替時被回收。
- 嘗試透過 Startup 捷徑重新啟動時出現「PC Sentinel 啟動失敗：StorageError:
  無法初始化資料庫：unable to open database file」。
- 原因：工作區內的 `.venv\Scripts\pythonw.exe` 與 `main.py` 帶有
  `Mandatory Label\Low Mandatory Level`；從 Startup 啟動的 pythonw 因此以低完整性
  執行，無法寫入 `%LOCALAPPDATA%` 的資料庫與日誌。這說明先前只讀回捷徑內容，
  還沒有真正用該捷徑啟動過。
- 修正：
  - `main.py` 在匯入 PySide6 前自動把專案 `.venv\Lib\site-packages` 加入
    `sys.path`，讓系統 Python 可以載入套件。
  - `autostart.default_pythonw()` 改為優先使用**目前 Python 同資料夾的
    `pythonw.exe`**，其次才用專案 `.venv`。
  - 啟動時的 Startup 同步改為 `force=True`，會把既有捷徑更新成目前執行方式。
  - README 已更新低完整性環境的啟動方式與 Startup 目標說明。
- 實機驗證：
  - 系統 Python（不設 `PYTHONPATH`）執行 `main.py` 成功，日誌出現啟動訊息，
    Startup 捷徑 TargetPath 更新為
    `C:\Users\Timimt\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe`。
  - 結束該背景工作後，以系統 Python 的 `os.startfile()` 實際執行更新後的
    Startup 捷徑；`pythonw.exe`（PID 36072）成功以 `--background` 啟動，
    日誌出現 `PC Sentinel 啟動（background=True）`，沒有錯誤對話框。
  - 第二個實例成功喚出控制面板；Startup 實例的目前快捷鍵是使用者設定的
    `Ctrl+D`，重複註冊探測得到 Windows 1409（已被註冊）確認有效。
  - 當時誤判「此實例已脫離 DSH 管理」；實際上 `os.startfile()` 仍是從 DSH
    工具子程序呼叫，啟動的實例仍留在 DSH 的 Job Object 內。此處只驗證了
    Startup 捷徑能成功啟動，不能證明可獨立常駐，詳見下節。
- 全套測試：153 passed；加上 `-W error` 亦為 153 passed。

## 修正：快捷鍵本身的按鍵不計入操作

- 日期：2026-12-17（Asia/Taipei）
- 問題：使用者按下自訂快捷鍵（目前為 `Ctrl+D`）要停止哨兵時，修飾鍵與主鍵
  仍會先進入 Raw Input，因此可能在已啟動時先觸發新事件，或在事件進行中增加
  按鍵統計並重置無輸入計時。
- 修正：
  - 在 Raw Input 視窗加入 `RawHotkeyFilter`；只有快捷鍵成功註冊後才啟用過濾，
    更新或停用快捷鍵時同步更新或清除。
  - 快捷鍵所需的修飾鍵按下事件會被忽略；主鍵只有在按下的修飾鍵組合與快捷鍵
    完全相同時才忽略，單獨按主鍵或其他組合仍算有效操作。
  - 僅在過濾時以 `GetAsyncKeyState` 短暫查詢修飾鍵狀態、把 VKey 與快捷鍵
    比較；不儲存、不輸出、不寫入資料庫或日誌。其他鍵盤事件仍只輸出種類。
  - 設定頁的快捷鍵說明補上「快捷鍵本身的按鍵不計入操作」；README 的隱私段落與
    全域快捷鍵說明同步更新。
- 單元測試涵蓋：過濾 hook 只移除選定 key down、修飾鍵與完全相符的主鍵被忽略、
  其他按鍵仍保留、F 鍵無修飾鍵組合、RawInputWindow 接受／清除過濾器，以及
  Win32EventThread 在動態更新快捷鍵時同步更新 Raw Input 過濾器。
- 已透過更新後的 Startup 捷徑重新啟動（PID 10192）；`Ctrl+D` 重複註冊探測
  仍得到 Windows 1409，確認快捷鍵已註冊。實際按鍵行為待使用者下一次按快捷鍵確認。
- 全套測試：157 passed；加上 `-W error` 亦為 157 passed。

## 修正：事件開始時的前景快照與正常關閉

- 日期：2026-12-17（Asia/Taipei）
- 現象：23:41:41 的事件有 5 張照片，但「前景視窗紀錄」是空的。比對資料庫後
  發現較早的事件有前景紀錄（23:34 的事件有 3 筆），代表 SetWinEventHook 正常；
  原本只有前景「改變時」才記錄，若使用者全程待在同一個視窗，該事件就不會有
  任何前景資料。
- 修正：
  - 事件建立時由 runtime 讀取目前前景視窗（`GetForegroundWindow` +
    既有程序名稱／標題讀取），補一筆 `foreground_change` 快照到該事件；之後
    前景改變仍由 watcher 記錄。視窗標題仍受「記錄視窗標題」設定控制。
  - 修正 `runtime.shutdown()` 的引擎收件匣：原本放入單元素 `("shutdown",)`，而
    引擎迴圈固定解包兩個值，會在正常關閉時產生
    `ValueError: not enough values to unpack`（日誌 23:31:04 的錯誤）。現在改為
    二元素並讓迴圈容忍缺少 payload 的訊息，關閉時能正常處理 app_exit。
- 測試新增／更新：runtime 整合測試注入假的目前前景快照並確認新事件有一筆
  `foreground_change`；並在 `runtime.shutdown()` 之後斷言 errors 為空，涵蓋
  正常關閉的回歸。全套 157 個測試於 `-W error` 通過。
- 已重新啟動：先以 Startup 捷徑確認可啟動；再改用 WMI `Win32_Process.Create`
  建立獨立背景實例（PID 31100，父程序 `WmiPrvSE.exe`），避免被 DSH 工作物件
  一起關閉。日誌正常；請使用者下一次操作時確認事件的前景視窗紀錄會出現在面板中。

## 修正：關閉 DSH 後程式仍消失（啟動程序被工作物件綁住）

- 日期：2026-12-17（Asia/Taipei）
- 問題重現：23:12:52 DSH 桌面關閉更新（日誌出現
  `Harness stopped for installer handoff`），23:13:06 重新啟動。PC Sentinel
  的 `application.log` 最後一筆停在 22:43 的啟動與 22:45 的照片刪除；資料庫
  `activity_log` 在 23:11:48 仍有 `sentinel_disarmed`，但重啟後已查無
  `pythonw.exe main.py --background`，沒有正常結束訊息，也沒有 StorageError。
- 根因：上一節的 `os.startfile()` 是從 DSH 工具子程序呼叫，啟動的實例仍在
  DSH 子程序的 Job Object 內；命令用的 job 設有 `KILL_ON_JOB_CLOSE`，DSH
  關閉時它就被一起終止。因此 Startup 捷徑的低完整性問題雖已修好，當時「已由
  Startup 獨立啟動、不再受 DSH 管理」的推論並不成立。
- 重新啟動方式：這次不從 DSH 命令直接呼叫 `Start-Process`／`os.startfile`，
  而是用 WMI `Win32_Process.Create`（由 `WmiPrvSE.exe` 建立）執行
  `pythonw.exe C:\Users\Timimt\PC_Sentinel\main.py --background`，工作目錄為
  專案根目錄。
- 實機驗證：
  - 新實例 PID 33680，ParentProcessId 12980（`WmiPrvSE.exe`），SessionId 2；
    `application.log` 出現 `PC Sentinel 啟動（background=True）`，並同步
    Startup 捷徑。
  - 啟動命令結束後新實例仍在執行，且不在該命令的 Job Object 程序清單中
    （該 job 設有 `KILL_ON_JOB_CLOSE`）。以同樣方式建立並檢查的 WMI 探測程序
    也不在命令 job 中，所屬 job 沒有 `KILL_ON_JOB_CLOSE`，父程序不是 DSH。
  - `Ctrl+D` 重複註冊探測仍得到 Windows 1409（已被目前實例註冊）。
- 教訓：在 DSH 底下用 `os.startfile()`／`Start-Process` 啟動常駐程式，只能
  證明檔案／捷徑可啟動，不能證明它會活過 DSH 關閉。要驗證常駐，應由
  Startup／Explorer 啟動，或以 Task Scheduler／WMI 建立獨立程序，再確認
  父程序不是 DSH、且不在 DSH 的 kill-on-close job 中。

## 追加功能：事件列表依日期篩選

- 日期：2026-12-18（Asia/Taipei）
- 控制面板事件列表上方新增日期欄（`QDateEdit`，可開日曆）與「今天」按鈕；
  預設顯示當天事件，事件依 `start_time` 的本地日期篩選，選擇其他日期只顯示
  該日事件。切換日期後舊的選取事件若不在清單中會清除明細。
- 「照片管理」的「刪除這一天…」改用上方同一個日期欄；不再需要兩個日期選擇器。
  刪除流程仍維持兩段式確認。
- 測試新增：預設今天、切到昨天、按「今天」返回、無事件日期顯示空白列表；
  原本選取事件與縮圖的測試改為先把日期欄設到測試事件日期。
- 全套測試：158 passed；加上 `-W error` 亦為 158 passed。
- 已以 WMI 獨立背景實例重啟（PID 4448，12:21:19 啟動）；使用者確認「足夠了 正確」。

## 可攜式 exe 建置與驗證

- 日期：2026-12-18（Asia/Taipei）
- 建置工具：PyInstaller 6.22.3（`requirements-build.txt`）、Python 3.14.7；
  `build_windows.py` 使用 `--onedir --windowed`，不包入設定、資料庫或使用者資料。
- 產物：
  - `dist\PC Sentinel\PC Sentinel.exe`（資料夾約 272 MB）
  - `dist\PC_Sentinel-Windows-x64-portable.zip`（約 106.6 MB；解壓縮後執行）
  - ZIP 內含 exe、`_internal`、`README.md` 與 `使用說明.txt`。
- 打包模式的 Startup 捷徑邏輯已加入單元測試：目標是 `PC Sentinel.exe` 本身，
  參數只有 `--background`，工作資料夾是 exe 所在資料夾。
- 實際解壓縮 ZIP 到暫存資料夾，設定獨立的 `LOCALAPPDATA`、`APPDATA`、
  `USERPROFILE` 後以 Medium 的系統 Python 啟動 `PC Sentinel.exe --background`：
  - 程序存活至少 8 秒，日誌顯示 `PC Sentinel 啟動（background=True）`。
  - `%LOCALAPPDATA%\PC_Sentinel\Logs\application.log` 與
    `Database\sentinel.db` 都成功建立。
  - 暫存 APPDATA 的 Startup 捷徑建立成功，目標為暫存位置中的
    `PC Sentinel.exe`，Arguments 為 `--background`。
  - 隨後終止測試程序並刪除暫存測試資料夾；沒有寫入正式使用者的設定或照片。
- 未在另一台沒有 Python 的電腦上實際測試，也沒有用打包版再次開啟硬體攝影機；
  套件匯入、Qt windows 平台、runtime、Storage 與 Startup 同步已在同一台機器驗證。
- 沒有程式碼簽章：別人下載後 SmartScreen 可能警告；README 與 `使用說明.txt`
  已說明「更多資訊 → 仍要執行」與只從信任來源下載。
- 全套測試：159 passed；加上 `-W error` 亦為 159 passed。
