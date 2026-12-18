# PC Sentinel（Preview）

PC Sentinel 是一個只在 **Windows 11 本機** 執行的活動哨兵。使用者開啟哨兵後，
它會使用 Windows Raw Input 與前景視窗事件判斷是否有實際操作，在事件期間用
網路攝影機定時拍照，並把事件、照片中繼資料、前景視窗紀錄與輸入統計存入本機
SQLite。程式不連網，也不記錄按鍵內容、剪貼簿、麥克風或螢幕畫面。

> 請只在你有權監控的電腦上使用，並遵守當地法律與設備使用者的隱私權。

## 直接使用（Windows 可攜式版）

下載：[PC Sentinel v1.0.0（Windows 可攜式版）（Preview）](https://github.com/Timimt/PC_Sentinel/releases/tag/v1.0.0)

不想安裝 Python 的人請使用維護者提供的 `PC_Sentinel-Windows-x64-portable.zip`
（可放在 GitHub Releases 或檔案分享空間）：

1. 下載後**先解壓縮整個 ZIP** 到任意資料夾（不要在壓縮檔內直接執行）。
2. 雙擊 `PC Sentinel` 資料夾內的 **`PC Sentinel.exe`**。
3. 這個建置沒有數位簽章；若 Windows SmartScreen 顯示警告，請選
   「更多資訊」→「仍要執行」。請只從你信任的來源下載。
4. 不需要安裝 Python、Qt 或 OpenCV。第一次啟動後可在「設定」調整攝影機、
   快捷鍵、保存期限等；預設登入後會用 Startup 捷徑自動常駐系統匣。
5. 如果之後移動了資料夾，請手動再執行一次 exe，它會更新 Startup 捷徑。
6. 設定、資料庫、照片與日誌都放在 `%LOCALAPPDATA%\PC_Sentinel`。

ZIP 內附 `使用說明.txt` 與 `README.md`。可攜式版一樣不連網；請參閱下方「隱私與硬性界線」。

## 功能特色

- 系統匣常駐：灰／綠／紅／黃四種狀態，單擊延遲 300 毫秒切換、雙擊開啟面板、
  右鍵選單操作。
- 全域快捷鍵：預設 `Ctrl+Alt+S` 可在任何程式前景時開啟／關閉哨兵；可在設定頁
  自訂或清除停用。快捷鍵本身的按鍵會從操作偵測中排除，不會觸發事件或重置計時。
- 事件制拍照：只在哨兵開啟且偵測到操作時拍照；事件開始、閒置逾時或手動停止
  都有明確的狀態轉換與攝影機釋放流程。
- 控制面板：顯示目前狀態、今日事件數與照片數、事件列表、最多 50 張縮圖、
  前景視窗紀錄；單擊縮圖可放大，並可用 Windows 預設相片應用程式開啟。
- 完整設定頁：攝影機索引、拍攝間隔、無輸入結束時間、每日上限、保存期限、
  是否記錄視窗標題、事件開始通知、切換哨兵快捷鍵、登入後自動常駐、照片資料夾。
- 資料保存：啟動時與每日清理過期照片；可手動刪除某一天或全部照片，兩者都有
  兩段式確認。事件與活動紀錄不會因照片清理而被刪除。
- 系統行為：防閒置睡眠、睡眠／喚醒、工作階段鎖定／解鎖紀錄、2 GB 磁碟空間
  門檻、每日照片上限、啟動時異常中斷復原。
- 單一實例：第二次啟動會請既有實例顯示控制面板，不會產生第二個哨兵。
- 開機常駐：以目前使用者的 Startup 捷徑啟動，不需要管理員權限，不改登錄檔。

## 系統需求

- Windows 11（x64）
- 可攜式版：不需要安裝 Python
- 從原始碼執行：Python 3.14（本專案以 **3.14.7** 實測）
- 可用的網路攝影機（硬體測試使用 ACER FHD，攝影機索引 0）
- 本專案實測套件版本：
  - PySide6 6.12.1
  - opencv-python 5.1.0.95
  - numpy 2.5.5
  - pytest 9.2.0

程式應以 **一般使用者權限** 啟動，不需要也不會要求系統管理員權限。

## 安裝

在 PowerShell 中：

```powershell
git clone https://github.com/Timimt/PC_Sentinel.git
cd PC_Sentinel
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

若電腦同時安裝多個 Python，請以 Python 3.14 建立 `.venv`。

### 建立可攜式版本（開發者）

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build_windows.py
```

建置會使用 PyInstaller 的 `--onedir --windowed`，輸出：

- `dist\PC Sentinel\PC Sentinel.exe`（可執行目錄）
- `dist\PC_Sentinel-Windows-x64-portable.zip`（要分享給其他人的整包；請解壓縮後執行）

打包後的 `PC Sentinel.exe` 會以自己作為 Startup 捷徑目標（參數
`--background`），不再需要 `.venv` 或系統 Python。建置產物與 `.build` 都在
`.gitignore` 中，不進入原始碼提交。

## 啟動與操作

### 一般啟動

```powershell
cd C:\Users\Timimt\PC_Sentinel
.\.venv\Scripts\python.exe main.py
```

也可用 `pythonw.exe main.py` 啟動，不會顯示 console 視窗。

若專案資料夾位於沙箱或低完整性工作區，`.venv\Scripts\python.exe`／`pythonw.exe`
可能繼承 Low Mandatory Level，導致無法收 Raw Input 或寫入 `%LOCALAPPDATA%`。
此時可改用系統 Python 直接執行 `main.py`（專案根目錄），例如：

```powershell
& "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe" main.py
```

`main.py` 會在匯入 PySide6 前自動把專案 `.venv\Lib\site-packages` 加入
`sys.path`，所以系統 Python 也能使用虛擬環境中的套件。

### 背景啟動

```powershell
.\.venv\Scripts\pythonw.exe main.py --background
```

`--background` 只顯示系統匣圖示，不自動開啟控制面板；開機常駐捷徑就是使用這個
參數。以系統 Python 啟動時，Startup 捷徑會使用同一個系統 Python 的
`pythonw.exe`；以專案 `.venv` 的 Python 啟動時則使用 `.venv\Scripts\pythonw.exe`。

### 單一實例

同一個 Windows session 只允許一個 PC Sentinel。重複啟動 `main.py` 時，第二個
程序會快速結束，並請第一個實例顯示控制面板（即使面板正被隱藏或最小化）。

### 全域快捷鍵

- 預設是 `Ctrl+Alt+S`。無論目前哪個程式有焦點，按下組合鍵都會切換哨兵：
  待命時啟動，已啟動或事件進行中時停止（與系統匣單擊相同的切換邏輯）。
- 可在「設定」的「切換哨兵快捷鍵」欄位自訂：單擊欄位後直接按想要的組合鍵。
  需包含 Ctrl、Alt、Shift 或 Win 修飾鍵；F1–F24 可單獨使用。按「清除」可停用。
- 若組合鍵已被其他程式或 Windows 使用，系統匣會顯示無法註冊的通知；請改用其他
  組合鍵。儲存設定後立即重新註冊，不需要重開程式。
- 按下這個快捷鍵時，組成它的修飾鍵與主鍵會被 Raw Input 過濾，不會被記錄為
  有效操作、不會觸發新事件，也不會重置「無輸入結束時間」；單獨按主鍵或按其他
  組合鍵仍正常算操作。

### 系統匣操作

| 操作 | 行為 |
|---|---|
| 單擊 | 等 300 毫秒確認不是雙擊後：待命時啟動哨兵，已啟動時停止哨兵。 |
| 雙擊 | 取消待處理的單擊並開啟控制面板。 |
| 右鍵 | 顯示「啟動哨兵／停止哨兵」、「開啟控制面板」、「開啟照片資料夾」、「結束程式」。 |
| 圖示顏色 | 灰色：待命；綠色：已啟動；紅色：事件進行中；黃色：攝影機或系統錯誤。 |

關閉控制面板視窗只會隱藏；真正結束程式要從系統匣右鍵選「結束程式」。若當時
哨兵仍在運作，會先顯示結束確認；進行中的事件以 `app_exit` 收尾。

### 控制面板

- 上方顯示目前狀態、今日事件數、今日照片數與啟動／停止按鈕。
- 事件列表只顯示上方日期選定的**當天事件**（依開始時間的本地日期；預設今天）。
  日期欄可開啟日曆切換，按「今天」可返回當天；沒有事件的日期顯示空白列表。
- 事件列表欄位：開始時間、結束時間、照片數、攝影機狀態、結束原因。
- 選取事件後，右側顯示最多 50 張照片縮圖與前景視窗紀錄。
- 單擊縮圖開啟「照片預覽」；「用相片應用程式開啟」會交給 Windows 預設相片 App。
- 下方「照片管理」使用上方選定的日期：按「刪除這一天…」刪除該日照片，或按
  「刪除全部照片…」刪除所有照片。
  刪除前會先詢問一次，再顯示一次「最後確認」；兩次都按 Yes 才會刪除檔案。
  事件與活動紀錄會保留。

## 設定

首次啟動會建立設定檔。設定頁中每一項都有說明文字。

| 設定 | 預設 | 範圍／選項 | 說明 |
|---|---|---|---|
| 攝影機 | 索引 0 | 0–3 | 要使用的彩色攝影機索引；紅外線攝影機不列入使用。 |
| 拍攝間隔 | 10 秒 | 5–60 秒 | 事件期間每隔多久拍一張照片。 |
| 無輸入結束時間 | 30 秒 | 10–120 秒 | 連續多久沒有有效輸入就結束事件，回到已啟動（ARMED）。 |
| 每日照片上限 | 1000 張 | 0 = 不限制 | 每天 00:00 以本地時間重置。 |
| 保存期限 | 90 天 | 30／90／180 天、永久 | 超過期限的照片檔會刪除並標記已刪除；事件與活動紀錄保留。 |
| 記錄視窗標題 | 開啟 | 開啟／關閉 | 關閉後只記錄程式名稱，視窗標題寫入 NULL。 |
| 事件開始時顯示通知 | 開啟 | 開啟／關閉 | 第一張照片拍攝前顯示一次系統匣通知。 |
| 切換哨兵快捷鍵 | `Ctrl+Alt+S` | 自訂組合；可清除停用 | 單擊欄位後按下組合鍵（需有 Ctrl／Alt／Shift／Win；F1–F24 可單獨使用）。 |
| 登入後自動常駐 | 開啟 | 開啟／關閉 | 建立或移除目前使用者的 Startup 捷徑。 |
| 照片資料夾 | `%LOCALAPPDATA%\PC_Sentinel\Photos` | 資料夾路徑 | 位於 OneDrive、文件、圖片或桌面時會警告並要求再次確認。 |

設定儲存在 `%LOCALAPPDATA%\PC_Sentinel\config.json`。儲存設定後會立即套用到
背景執行期；攝影機索引與照片資料夾在下次開啟攝影機時生效。

## 事件與拍攝規則

1. 按「啟動哨兵」後進入 **ARMED（已啟動）**。啟動後 1 秒內的輸入不計入事件，
   給使用者時間移開滑鼠。
2. ARMED 或事件進行中（CAPTURING／ERROR）收到有效輸入（鍵盤按下、滑鼠點擊、
   移動或滾輪）時建立事件；第一個有效輸入會啟動第一次拍攝。事件開始時會先
   記錄一次目前前景視窗快照（即使沒有切換視窗也有一筆），之後前景改變時再記錄。
3. 事件期間每隔「拍攝間隔」拍一張；若連續「無輸入結束時間」沒有輸入，就結束
   事件並回到 ARMED（哨兵仍開啟）。按「停止哨兵」才會回到 IDLE。
4. 每張照片約需暖機 30 個畫面／1.5 秒才拍攝；每次只保留本次拍攝結果。
5. 攝影機開啟失敗時，事件仍會記錄，狀態變 ERROR（黃色）；新事件第一次開啟失敗
   不重試，事件中途失敗每 10 秒重試。
6. 達每日上限後停止拍照，寫入 `photo_skipped_daily_cap` 並通知；午夜重置後若
   事件仍在進行且未逾時，可重新開始拍照。
7. 可用磁碟空間低於 **2 GB** 時停止拍照，寫入 `disk_low` 並通知；已建立的事件
   仍會記錄到無輸入逾時。啟動時也會先檢查一次。
8. 每個事件之後都會寫入輸入統計區間；只記錄次數，不記錄按鍵值、滑鼠座標或
   滾輪方向。

### 狀態

| 狀態 | 顯示 | 意義 |
|---|---|---|
| `IDLE` | 待命 | 哨兵未開啟；不記錄事件、不開攝影機。 |
| `ARMED` | 已啟動 | 哨兵已開啟，等待有效輸入；防止閒置睡眠。 |
| `CAPTURING` | 事件進行中 | 攝影機已開啟或即將開啟，正在記錄事件。 |
| `ERROR` | 系統或攝影機錯誤 | 事件仍在進行；攝影機或磁碟發生可復原錯誤，已停止或重試拍照。 |

## 隱私與硬性界線

- **不記錄按鍵內容、掃描碼、滑鼠座標或滾輪方向**；Raw Input 一般只回報輸入
  種類。為了排除目前註冊的全域快捷鍵，鍵盤 VKey 會短暫與快捷鍵組合比對，
  只用於丟棄該快捷鍵自己的按鍵，不儲存、不輸出、不寫入任何紀錄。
- **不抓剪貼簿、不錄音、不擷取螢幕畫面**。
- **不連網**：程式碼不使用 socket、requests、urllib 或 HTTP client，也沒有任何
  網路傳輸；照片只留在本機（除非使用者自行把照片資料夾放到同步資料夾）。
- **視窗標題只進入 SQLite 的 `activity_log`**；`application.log` 絕不寫入視窗
  標題或按鍵內容。若不想要標題，可在設定關閉「記錄視窗標題」。
- **攝影機只在事件期間開啟**；事件中斷、手動停止、逾時、睡眠或程式結束都會
  送出釋放要求。攝影機暖機／拍攝時會檢查取消旗標，停止後不再拍新照片。
- 預設照片資料夾位於 `%LOCALAPPDATA%\PC_Sentinel\Photos`，不在 OneDrive。
  若把資料夾改到 OneDrive、文件、圖片或桌面，會顯示警告並要求確認。
- **不修改系統電源計畫、登錄檔或隱私權設定**，也不要求管理員權限。
- 應用程式不會隱藏自己或繞過 Windows 保護；它以一般前景程式與系統匣圖示運作。

## 系統行為

- **防止閒置睡眠**：ARMED／事件進行中呼叫
  `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`；不要求關閉螢幕。
  回到 IDLE 或程式結束時重設為 `ES_CONTINUOUS`。
- **睡眠／喚醒**：接收 `WM_POWERBROADCAST`。`PBT_APMSUSPEND` 會立即以
  `sleep` 結束進行中的事件、釋放攝影機並寫入 `power_suspend`；
  `PBT_APMRESUMEAUTOMATIC` 寫入 `power_resume`，若哨兵仍開啟就回到 ARMED，
  不自動恢復前一個事件。若 Windows 直接斷電或未收到 suspend，下次啟動時由
  異常中斷復原處理。
- **鎖定／解鎖**：以 `WTSRegisterSessionNotification` 及
  `WM_WTSSESSION_CHANGE` 接收，寫入 `session_lock`／`session_unlock`。
- **保存期限清理**：啟動時與每日第一次 tick 執行；只處理 `photos.deleted=0`
  的資料，刪除檔案後把 `photos.deleted` 設為 1；事件與活動紀錄保留。
  刪除前會驗證路徑必須嚴格位於照片根目錄之下。
- **異常中斷復原**：啟動時找出 `end_time IS NULL` 的事件，以最後一張照片或
  輸入統計區間的時間補上 `end_time`（都沒有時用開始時間），
  `end_reason=crash_recovered`，寫入 `startup_recovery` 並通知
  「上次哨兵異常結束，已還原紀錄」；啟動後保持 IDLE，不自動開啟哨兵。
- **單一實例**：以 `Local\PC_Sentinel_SingleInstance` named mutex 防止重複實例；
  第二個實例以自訂視窗訊息請既有實例顯示控制面板。
- **全域快捷鍵**：在訊息執行緒的隱藏視窗以 `RegisterHotKey`／`WM_HOTKEY` 註冊；
  設定變更會張貼更新訊息，在訊息執行緒重新註冊或解除，不佔用前景焦點。
  成功註冊後，同一個訊息執行緒的 Raw Input 視窗會同步啟用快捷鍵按鍵過濾；
  停用或註冊失敗時會清掉過濾。
- **開機常駐**：`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\PC Sentinel.lnk`
  原始碼模式指向啟動時所用 Python 同資料夾的 `pythonw.exe`（系統 Python 或
  `.venv` 皆可），參數為 `main.py --background`；打包版則直接指向
  `PC Sentinel.exe`，參數為 `--background`。每次啟動或儲存設定時會重新同步，
  停用設定只會移除這個捷徑。

## 已知限制

- **鎖定畫面與登入畫面**使用 Windows 安全桌面，一般程式無法接收其中的輸入，
  也無法拍攝。本程式的保證範圍只限於使用者桌面已解鎖時；設定頁也有相同提醒。
- **闔上筆電上蓋**時，Windows 可能依其電源設定直接睡眠；本程式不會修改電源
  設定。收到 suspend 時會立即結束事件；若直接斷電，則由下次啟動的異常中斷
  復原將事件標為 `crash_recovered`。
- 攝影機影像解析度由裝置與驅動程式決定；實測的 ACER FHD 攝影機（索引 0）
  拾取到 **1920×1080**，而非原先規格的 1280×720，此例外已由使用者確認接受。
- 攝影機下拉選單是索引 0–3；為了遵守「攝影機只在事件期間開啟」，不會在設定頁
  自動開啟鏡頭列舉名稱。紅外線攝影機不列入使用。
- 睡眠／喚醒的實際硬體睡眠尚未在本次實機測試中觸發；已以真實的 Win32 訊息視窗
  及引擎／runtime 測試驗證，實際斷電路徑由異常中斷復原與啟動測試涵蓋。
- 開機常駐的捷徑內容已實機讀回驗證；尚未實際登出後重新登入 Windows 測試登入啟動。
- 在低完整性工作區（例如 DSH 沙箱）中，`.venv\Scripts\pythonw.exe` 可能繼承
  Low Mandatory Level，會造成 Startup 啟動失敗（無法開啟資料庫）；因此
  `main.py` 會自行載入 `.venv\Lib\site-packages`，開機捷徑改用系統 Python 的
  `pythonw.exe`。這不影響一般 Windows 桌面使用 `.venv` 啟動的情況。
- 照片資料夾若設定到與程式資料不同磁碟機，目前以相對路徑儲存照片的設計不支援
  跨磁碟機；請使用同一磁碟機上的資料夾。
- Windows 保留或已被其他程式佔用的快捷鍵組合可能無法註冊（例如牽涉系統保留鍵）；
  程式會顯示錯誤通知，請改用其他組合。

## 資料位置

所有資料預設位於 `%LOCALAPPDATA%\PC_Sentinel\`：

| 路徑 | 內容 |
|---|---|
| `config.json` | 設定。 |
| `Database\sentinel.db` | SQLite 資料庫：`events`、`photos`、`activity_log`、`input_buckets`。 |
| `Photos\<日期>\Event_<時間>\` | 事件照片，例如 `20261217_133917_514.jpg`。 |
| `Logs\application.log` | 程式層級日誌；不包含視窗標題或按鍵內容。 |

SQLite 使用 WAL 模式與單一寫入執行緒；時間以含時區的 ISO 8601 儲存。
`events` 表保存事件開始／結束時間、照片數、攝影機狀態、結束原因與資料夾；
`photos` 表保存照片中繼資料與 `deleted` 標記；`activity_log` 保存前景視窗與
系統／哨兵活動；`input_buckets` 保存每 30 秒的輸入次數。

## 專案結構

| 檔案／目錄 | 角色 |
|---|---|
| `main.py` | 程式進入點：Qt、單一實例、系統匣、控制面板、設定、開機常駐同步。 |
| `runtime.py` | 背景協調層：Win32 訊息執行緒、引擎執行緒、攝影機執行緒、Storage 寫入執行緒。 |
| `event_engine.py` | 純 Python 狀態機與動作決策（不直接觸碰 Win32／Qt／檔案）。 |
| `raw_input.py` | Raw Input 隱藏訊息視窗；只回報輸入種類。 |
| `foreground.py` | 前景視窗變更監聽。 |
| `camera.py` | OpenCV 攝影機工作階段與 `CameraWorker`。 |
| `storage.py` | SQLite schema、WAL、單一寫入執行緒。 |
| `retention.py` | 保存期限清理、手動刪除與路徑安全檢查。 |
| `power_session.py` | 電源狀態、`WM_POWERBROADCAST`、WTS 工作階段通知、顯示面板訊息。 |
| `hotkey.py` | 全域快捷鍵字串正規化、支援按鍵與 Windows RegisterHotKey 參數。 |
| `tray.py` | 系統匣圖示、選單、單擊／雙擊與通知節流。 |
| `ui_main.py` | 控制面板、照片預覽、照片管理、縮圖與前景紀錄。 |
| `ui_settings.py` | 設定頁與路徑警告確認。 |
| `autostart.py` | 使用者 Startup 捷徑建立／移除。 |
| `single_instance.py` | named mutex 與第二次啟動的喚回訊息。 |
| `build_windows.py` | PyInstaller 建置 Windows onedir 可攜式版並建立 ZIP。 |
| `requirements-build.txt` | 建置工具（PyInstaller）的固定版本。 |
| `config.py`、`clock.py` | 設定讀寫／時鐘抽象。 |
| `camera_test.py`、`phase3_probe.py` | 硬體／Win32 手動探測腳本（會使用真實攝影機或桌面輸入，非自動測試）。 |
| `tests/` | 單元與整合測試。 |
| `docs/manual_test_results.md` | 各 Phase 的實機測試紀錄。 |

## 測試

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -W error -m pytest -q
```

目前全套為 **159 passed**。測試全部使用假時鐘、假輸入、假攝影機與 Qt offscreen，
不會開啟硬體攝影機，也不會用模擬鍵盤／滑鼠觸發真實事件。涵蓋：

- 時鐘、設定驗證、事件引擎完整狀態機。
- SQLite 寫入、查詢、WAL、每日計數。
- Raw Input 解析、前景視窗解析。
- 攝影機工作階段、`CameraWorker`、事件引擎整合。
- 執行期接線、電源／鎖定／磁碟空間／異常復原。
- 系統匣、控制面板、設定頁、照片預覽與兩段式刪除確認。
- Startup 捷徑建立／移除（含實際 PowerShell `.lnk`）、單一實例 mutex 與喚回訊息。
- 快捷鍵解析、設定頁快捷鍵欄位與驗證、RegisterHotKey 註冊／解除與 WM_HOTKEY
  接收、runtime 的 toggle_hotkey 切換與動態更新。
- Startup 目標選擇（目前 Python 的 pythonw 優先）、以及以系統 Python 載入
  `.venv` 套件的啟動方式。
- 已註冊快捷鍵的修飾鍵與主鍵過濾、與快捷鍵無關的按鍵仍算有效操作。
- 事件列表依選定日期篩選（預設今天）、「今天」按鈕與空日期顯示。
- 打包版（frozen）Startup 目標使用 exe 本身且只帶 `--background`。

手動硬體探測需在已解鎖的一般 Windows 桌面執行，且 `camera_test.py` 會開啟攝影機；
請先確認可以開啟攝影機再執行。實機測試結果與同意接受的解析度例外見
[docs/manual_test_results.md](docs/manual_test_results.md)。

## 開發備註

- 本專案的 `.venv` 使用 Python 3.14.7；若在沙箱或受限完整性環境中執行，
  Raw Input 可能收不到 `WM_INPUT`，需在日常桌面或具一般使用者權限的 Python 啟動。
- 程式碼與 UI 使用繁體中文，程式識別字使用英文。
- 設定、路徑與保留期限的驗證集中在 `config.py`；任何照片刪除都會先經過
  `retention.is_path_within_photos_root()` 檢查。
- 若從 DSH 子程序測試常駐，`Start-Process`、`os.startfile()` 或直接執行 Python
  仍可能繼承 DSH 的 kill-on-close Job Object，DSH 關閉時程式會一起結束。
  正式使用請由 Windows 的 Startup 捷徑或桌面啟動；若必須從 DSH 驗證，請改用
  Task Scheduler／WMI 建立獨立程序，再確認命令結束後程序仍在、父程序不是 DSH，
  且不在該命令的 Job Object 中。
