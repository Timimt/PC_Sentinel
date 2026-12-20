# PC Sentinel（Preview）

PC Sentinel 是一個只在 Windows 11 本機執行的活動哨兵。開啟後，它會使用 Windows
Raw Input 與前景視窗事件判斷是否有實際操作；事件期間定時用網路攝影機拍照，並
把事件、照片資訊、前景視窗紀錄與輸入統計存在本機 SQLite。程式不連網，也不記錄
按鍵內容、剪貼簿、麥克風或螢幕畫面。

> 請只在你有權監控的電腦上使用，並遵守當地法律與設備使用者的隱私權。

## 功能

- 系統匣四種狀態圖示，單擊可切換哨兵、雙擊開啟控制面板、右鍵開啟選單。
- 全域快捷鍵：預設 `Ctrl+Alt+S`，可在設定自訂或清除停用。按快捷鍵本身不會被
  計入操作。
- 依實際操作觸發事件：只在哨兵已啟動且有有效輸入時拍照，事件期間每隔設定的
  秒數拍一張。
- 控制面板：顯示目前狀態、今日事件數／照片數；可切換日期查看當天事件、照片縮圖
  與前景視窗紀錄。單擊縮圖可放大，或用 Windows 相片應用程式開啟。
- Windows Hello 保護：每次重新開啟控制面板前都要驗證身分（臉部、指紋或 PIN）。
- 外接設備紀錄：開啟哨兵後有裝置接入或斷開時，會記錄時間、動作與裝置，事件
  列表以紅字標示。
- 照片管理：可刪除所選日期的照片或全部照片，兩者都有兩段式確認；事件與活動
  紀錄會保留。
- 設定頁：攝影機索引、拍攝間隔、無輸入結束時間、每日上限、保存期限、是否記錄
  視窗標題、事件開始通知、切換哨兵快捷鍵、登入後自動常駐、照片資料夾。
- 保存期限清理、每日照片上限、磁碟空間低於 2 GB 時停止拍照、意外中斷後復原。
- 單一實例；第二次啟動會請既有實例顯示控制面板。
- 開機常駐：在使用者的 Startup 資料夾建立捷徑，不需要管理員權限。

## 系統需求

- Windows 11（x64）
- 從原始碼執行：Python 3.14
- 相依套件：見 `requirements.txt`
- 可用的網路攝影機
- 已設定的 Windows Hello（開啟控制面板時需要）
- 以一般使用者權限啟動；不需要管理員權限

## 安裝與啟動

```powershell
git clone https://github.com/Timimt/PC_Sentinel.git
cd PC_Sentinel
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

`--background` 只顯示系統匣圖示，不自動開啟控制面板：

```powershell
.\.venv\Scripts\pythonw.exe main.py --background
```

Windows 的 Raw Input 需要一般桌面權限；若從受限的沙箱或低權限環境執行，可能收不到
`WM_INPUT` 或無法寫入 `%LOCALAPPDATA%`。請在日常桌面啟動。

### Windows Hello

- 控制面板從隱藏狀態開啟時（系統匣雙擊、右鍵「開啟控制面板」、第二次啟動，
  或非 `--background` 啟動），會先顯示 Windows Hello 驗證提示。驗證成功才顯示面板。
- 面板已經顯示時，再次開啟只會帶到前景，不重複驗證；關閉隱藏後再開需要重新驗證。
- `--background` 開機常駐在登入時不會要求驗證，因為控制面板沒有被打開。
- 驗證由 Windows 的系統提示處理，PC Sentinel 不保存生物特徵或驗證結果。
- 未設定 Windows Hello 或裝置不可用時，面板不會開啟，系統匣會顯示提示。請到
  Windows 設定 → 帳戶 → 登入選項設定 PIN、指紋或臉部辨識。

### 可攜式 exe

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build_windows.py
```

建置使用 PyInstaller 的 `--onedir --windowed`，輸出位於 `dist\`：
`PC Sentinel\PC Sentinel.exe`，以及可分享的
`PC_Sentinel-Windows-x64-portable.zip`。解壓縮後直接執行 exe，不需要安裝 Python；
打包版的 Startup 捷徑會指向 exe 本身，參數為 `--background`。建置產物不進入
原始碼提交。

## 設定

| 設定 | 預設 | 範圍／選項 | 說明 |
|---|---|---|---|
| 攝影機 | 索引 0 | 0–3 | 要使用的彩色攝影機索引；紅外線攝影機不列入使用。 |
| 拍攝間隔 | 10 秒 | 5–60 秒 | 事件期間每隔多久拍一張照片。 |
| 無輸入結束時間 | 30 秒 | 10–120 秒 | 連續多久沒有有效輸入就結束事件，回到已啟動（ARMED）。 |
| 每日照片上限 | 1000 張 | 0 = 不限制 | 每天 00:00 以本地時間重置。 |
| 保存期限 | 90 天 | 30／90／180 天、永久 | 超過期限的照片檔會刪除並標記已刪除；事件與活動紀錄保留。 |
| 記錄視窗標題 | 開啟 | 開啟／關閉 | 關閉後只記錄程式名稱，視窗標題寫入 NULL。 |
| 事件開始時顯示通知 | 開啟 | 開啟／關閉 | 第一張照片拍攝前顯示一次系統匣通知。 |
| 切換哨兵快捷鍵 | `Ctrl+Alt+S` | 可自訂或清除停用 | 需包含 Ctrl、Alt、Shift 或 Win；F1–F24 可單獨使用。 |
| 登入後自動常駐 | 開啟 | 開啟／關閉 | 建立或移除目前使用者的 Startup 捷徑。 |
| 照片資料夾 | `%LOCALAPPDATA%\PC_Sentinel\Photos` | 資料夾路徑 | 位於 OneDrive、文件、圖片或桌面時會警告並要求再次確認。 |

設定儲存在 `%LOCALAPPDATA%\PC_Sentinel\config.json`。

## 事件與拍攝規則

1. 按「啟動哨兵」後進入 ARMED。啟動後 1 秒內的輸入不計入事件。
2. 收到有效輸入（鍵盤按下、滑鼠點擊、移動或滾輪）時建立事件；第一個輸入會啟動
   第一次拍攝。事件開始時記錄一次目前前景視窗，之後視窗改變時再記錄。
3. 事件期間每隔「拍攝間隔」拍一張；連續「無輸入結束時間」沒有輸入就結束事件並
   回到 ARMED。按「停止哨兵」才會回到 IDLE。
4. 每張照片拍攝前會先暖機；攝影機開啟失敗時事件仍會記錄，狀態變成 ERROR。
   新事件第一次開啟失敗不重試；事件中途失敗每 10 秒重試。
5. 達每日上限後停止拍照並通知；達 2 GB 磁碟空間下限時停止拍照並通知。
6. 每個事件會寫入輸入統計區間；只記錄次數，不記錄按鍵值、滑鼠座標或滾輪方向。

### 外接設備接入／斷開

每次按下「啟動哨兵」時，程式會記下當時的 PnP 裝置清單；之後大約每秒比對一次。
期間若有不在原本清單中的裝置出現，會在 `activity_log` 寫入
`external_device_attached`；若有原本存在的裝置消失，會寫入
`external_device_detached`。兩者都包含偵測時間、裝置顯示名稱與類別。事件進行
中發生的變化會連結到該事件；「已啟動」但還沒有事件時發生的變化也會記錄，只是
沒有 `event_id`。

事件列表的「外接設備」欄顯示「有」，整列字體改為紅色。控制面板左側的「外接
設備紀錄（所選日期）」會列出時間、動作（接入／斷開／輸入）與裝置。按下「停止
哨兵」後回到待命狀態，就不再比對。

Windows 沒有可靠的「內建與外接」硬體旗標，這裡以「開啟後才出現或消失的 PnP
裝置」為準，並排除軟體與根節點（`SWD`、`SW`、`ROOT`）。因此內建裝置若在期間
重新列舉，也可能被記錄。比對間隔約 1 秒，紀錄時間是偵測到的時間；不到一次
輪詢就完成插拔的裝置可能漏記。這項功能只記錄，不會阻止裝置使用。

另外，若事件期間有開啟前不在清單中的鍵盤或滑鼠送來 Raw Input，仍會寫入一筆
`external_device_input`（同一事件、同一裝置只記一次）。原始裝置路徑只用於當次
比對，不寫入資料庫或日誌；PnP 紀錄只保存顯示名稱與類別，不保存 instance ID。

| 狀態 | 顯示 | 意義 |
|---|---|---|
| `IDLE` | 待命 | 哨兵未開啟。 |
| `ARMED` | 已啟動 | 等待有效輸入；防止閒置睡眠。 |
| `CAPTURING` | 事件進行中 | 攝影機已開啟或即將開啟，正在記錄事件。 |
| `ERROR` | 系統或攝影機錯誤 | 事件仍在進行；攝影機或磁碟發生可復原錯誤。 |

## 隱私

- **不記錄按鍵內容、掃描碼、滑鼠座標或滾輪方向**。Raw Input 一般只回報輸入種類。
  為了排除已註冊的全域快捷鍵，鍵盤 VKey 會短暫與快捷鍵組合比對，只用於過濾該
  快捷鍵自己的按鍵，不儲存、不輸出、不寫入紀錄。
- **不抓剪貼簿、不錄音、不擷取螢幕畫面。**
- **不連網**：程式碼不使用 socket、requests、urllib 或 HTTP client；照片只留在
  本機，除非使用者自行把照片資料夾放到同步資料夾。
- **視窗標題只進入 SQLite 的 `activity_log`**；`application.log` 不寫入視窗標題
  或按鍵內容。可在設定關閉「記錄視窗標題」。
- **攝影機只在事件期間開啟**；事件結束、手動停止、睡眠或程式結束都會送出釋放
  要求。暖機／拍攝時會檢查取消旗標，停止後不再拍新照片。
- 不修改系統電源計畫、登錄檔或隱私權設定；不要求管理員權限。
- 應用程式以一般前景程式與系統匣圖示運作，不會隱藏自己或繞過 Windows 保護。

## 系統行為

- **防止閒置睡眠**：ARMED／事件進行中呼叫
  `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`；不要求關閉螢幕。
  回到 IDLE 或程式結束時重設為 `ES_CONTINUOUS`。
- **睡眠／喚醒**：接收 `WM_POWERBROADCAST`。`PBT_APMSUSPEND` 會立即以 `sleep`
  結束進行中的事件、釋放攝影機並寫入 `power_suspend`；`PBT_APMRESUMEAUTOMATIC`
  寫入 `power_resume`，若哨兵仍開啟就回到 ARMED，不自動恢復前一個事件。若 Windows
  直接斷電或未收到 suspend，下次啟動時由異常中斷復原處理。
- **鎖定／解鎖**：以 `WTSRegisterSessionNotification` 及 `WM_WTSSESSION_CHANGE`
  接收，寫入 `session_lock`／`session_unlock`。
- **保存期限清理**：啟動時與每日第一次 tick 執行；只處理 `photos.deleted=0` 的
  資料，刪除檔案後設 `photos.deleted=1`；事件與活動紀錄保留。刪除前會驗證路徑
  必須嚴格位於照片根目錄之下。
- **異常中斷復原**：啟動時找出 `end_time IS NULL` 的事件，以最後一張照片或輸入
  統計區間的時間補上 `end_time`（都沒有時用開始時間），
  `end_reason=crash_recovered`，寫入 `startup_recovery` 並通知；啟動後保持 IDLE。
- **單一實例**：以 `Local\PC_Sentinel_SingleInstance` named mutex 防止重複實例。
- **全域快捷鍵**：在訊息執行緒的隱藏視窗以 `RegisterHotKey`／`WM_HOTKEY` 註冊；
  設定變更會重新註冊或解除。快捷鍵註冊成功後，Raw Input 視窗會同步啟用忽略該
  快捷鍵的過濾；停用或註冊失敗時清除。
- **開機常駐**：`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\PC Sentinel.lnk`
  原始碼模式指向啟動時所用 Python 的 `pythonw.exe`（參數 `main.py --background`）；
  打包版指向 `PC Sentinel.exe`（參數 `--background`）。

## 已知限制

- **鎖定畫面與登入畫面**使用 Windows 安全桌面，一般程式無法接收其中的輸入，也
  無法拍攝。範圍只限於使用者桌面已解鎖時。
- **闔上筆電上蓋**時，Windows 可能依其電源設定直接睡眠；本程式不會修改電源設定。
- 攝影機實際解析度由裝置與驅動程式決定。
- 攝影機選單是索引 0–3；不會在設定頁自動開啟攝影機列舉名稱。
- 照片資料夾若與程式資料位於不同磁碟機，目前以相對路徑儲存照片的方式不支援；
  請使用同一磁碟機上的資料夾。
- Windows 保留或已被其他程式佔用的快捷鍵可能無法註冊；程式會顯示通知。
- 硬體睡眠／喚醒與實際登入啟動的相容性會因 Windows 與裝置設定而不同。

## 資料位置

所有資料預設位於 `%LOCALAPPDATA%\PC_Sentinel\`：

| 路徑 | 內容 |
|---|---|
| `config.json` | 設定。 |
| `Database\sentinel.db` | SQLite：`events`、`photos`、`activity_log`、`input_buckets`。 |
| `Photos\<日期>\Event_<時間>\` | 事件照片，例如 `YYYYMMDD_HHMMSS_mmm.jpg`。 |
| `Logs\application.log` | 程式層級日誌；不包含視窗標題或按鍵內容。 |

SQLite 使用 WAL 模式與單一寫入執行緒。`events` 保存事件起訖時間、照片數、攝影機
狀態、結束原因與資料夾；`photos` 保存照片中繼資料與 `deleted` 標記；
`activity_log` 保存前景視窗與系統／哨兵活動；`input_buckets` 保存每 30 秒的輸入
次數。

## 專案結構

| 檔案／目錄 | 角色 |
|---|---|
| `main.py` | 進入點：Qt、單一實例、系統匣、控制面板、設定、開機常駐同步。 |
| `runtime.py` | 背景協調：Win32 訊息、引擎、攝影機、Storage 執行緒。 |
| `event_engine.py` | 事件狀態機與動作決策。 |
| `raw_input.py` | Raw Input 隱藏訊息視窗。 |
| `device_watch.py` | 以 SetupAPI 取得 PnP 裝置清單與名稱。 |
| `foreground.py` | 前景視窗變更監聽與快照。 |
| `camera.py` | OpenCV 攝影機工作階段與 `CameraWorker`。 |
| `storage.py` | SQLite schema、WAL、單一寫入執行緒。 |
| `retention.py` | 保存期限清理、手動刪除與路徑安全檢查。 |
| `power_session.py` | 電源狀態、睡眠／喚醒、WTS 工作階段通知與自訂訊息。 |
| `hotkey.py` | 全域快捷鍵正規化與 Windows RegisterHotKey 參數。 |
| `tray.py` | 系統匣圖示、選單、單擊／雙擊與通知節流。 |
| `ui_main.py` | 控制面板、照片預覽、照片管理、縮圖與前景紀錄。 |
| `ui_settings.py` | 設定頁與路徑警告確認。 |
| `autostart.py` | 使用者 Startup 捷徑建立／移除。 |
| `single_instance.py` | named mutex 與第二次啟動的喚回訊息。 |
| `windows_hello.py` | Windows Hello 可用性與 UserConsentVerifier 驗證包裝。 |
| `ui_auth.py` | 控制面板的驗證流程；取消或失敗時不顯示面板。 |
| `build_windows.py` | PyInstaller 建置 Windows 可攜式版並建立 ZIP。 |
| `requirements-build.txt` | 建置工具版本。 |
| `config.py`、`clock.py` | 設定讀寫／時鐘抽象。 |
| `camera_test.py`、`phase3_probe.py` | 手動硬體／Win32 探測腳本。 |
| `tests/` | 單元與整合測試。 |

## 測試

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -W error -m pytest -q
```

目前全套為 **172 passed**。測試使用假時鐘、假輸入、假攝影機與 Qt offscreen，
不會開啟硬體攝影機，也不會用模擬鍵盤／滑鼠觸發真實事件。涵蓋事件引擎、儲存、
Raw Input／前景解析、攝影機工作階段、執行期接線、系統匣、控制面板、設定頁、
刪除確認、快捷鍵、Windows Hello 驗證流程、外接設備接入／斷開與 PnP 比對、自動啟動與
packaged（frozen）Startup 目標。

`camera_test.py` 會開啟攝影機；請在已解鎖的 Windows 桌面手動執行。
