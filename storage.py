"""SQLite 儲存層：建表、WAL、單一寫入執行緒與查詢。"""

from __future__ import annotations

import queue
import sqlite3
import threading
from concurrent.futures import Future
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, TypeVar

from clock import to_iso8601

T = TypeVar("T")

CAMERA_STATUSES = ("ok", "failed", "unavailable")
SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    start_time TEXT NOT NULL,
    end_time TEXT,
    end_reason TEXT,
    photo_count INTEGER NOT NULL DEFAULT 0 CHECK (photo_count >= 0),
    photo_fail_count INTEGER NOT NULL DEFAULT 0 CHECK (photo_fail_count >= 0),
    camera_status TEXT NOT NULL DEFAULT 'unavailable'
        CHECK (camera_status IN ('ok', 'failed', 'unavailable')),
    folder_path TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_start_time ON events(start_time);

CREATE TABLE IF NOT EXISTS photos (
    photo_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    taken_at TEXT NOT NULL,
    file_path TEXT NOT NULL,
    is_dark INTEGER NOT NULL DEFAULT 0 CHECK (is_dark IN (0, 1)),
    file_size INTEGER NOT NULL DEFAULT 0 CHECK (file_size >= 0),
    deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_photos_event_id ON photos(event_id);
CREATE INDEX IF NOT EXISTS idx_photos_taken_at ON photos(taken_at);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT REFERENCES events(event_id),
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    process_name TEXT,
    window_title TEXT CHECK (window_title IS NULL OR length(window_title) <= 200),
    detail TEXT
);

CREATE INDEX IF NOT EXISTS idx_activity_log_ts ON activity_log(ts);
CREATE INDEX IF NOT EXISTS idx_activity_log_event_id ON activity_log(event_id);

CREATE TABLE IF NOT EXISTS input_buckets (
    bucket_start TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    key_down_count INTEGER NOT NULL DEFAULT 0 CHECK (key_down_count >= 0),
    mouse_click_count INTEGER NOT NULL DEFAULT 0 CHECK (mouse_click_count >= 0),
    mouse_move_count INTEGER NOT NULL DEFAULT 0 CHECK (mouse_move_count >= 0),
    PRIMARY KEY (event_id, bucket_start)
);

CREATE INDEX IF NOT EXISTS idx_input_buckets_bucket_start ON input_buckets(bucket_start);
"""


class StorageError(RuntimeError):
    """儲存層的一般錯誤。"""


class StorageClosedError(StorageError):
    """儲存層已關閉仍嘗試操作。"""


def default_event_folder(start_time: datetime) -> str:
    """預設事件資料夾，相對於 PC_Sentinel 資料根目錄。"""
    if start_time.tzinfo is None or start_time.utcoffset() is None:
        raise ValueError("事件開始時間必須包含時區偏移")
    return f"Photos/{start_time:%Y-%m-%d}/Event_{start_time:%Y%m%d_%H%M%S}"


def _normalise_window_title(window_title: str | None) -> str | None:
    if window_title is None:
        return None
    return str(window_title)[:200]


def _validate_count(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} 必須是非負整數")
    return value


class Storage:
    """SQLite 儲存層。

    寫入（以及查詢）都排入同一個 queue.Queue，由專屬的寫入執行緒持有唯一
    的 sqlite3 連線；每筆操作完成後 commit。其他執行緒不會直接使用該連線。
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        request_timeout: float = 15.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.request_timeout = float(request_timeout)
        self.writer_thread_id: int | None = None

        self._queue: queue.Queue[Any] = queue.Queue()
        self._stop_sentinel = object()
        self._state_lock = threading.Lock()
        self._accepting = True
        self._ready = threading.Event()
        self._start_error: BaseException | None = None
        self._writer_thread = threading.Thread(
            target=self._writer_loop,
            name="PC-Sentinel-DB",
            daemon=True,
        )
        self._writer_thread.start()

        if not self._ready.wait(timeout=self.request_timeout):
            raise StorageError("資料庫寫入執行緒啟動逾時")
        if self._start_error is not None:
            with self._state_lock:
                self._accepting = False
            self._writer_thread.join(timeout=self.request_timeout)
            raise StorageError(f"無法初始化資料庫：{self._start_error}") from self._start_error

    # ------------------------------------------------------------------
    # 執行緒與連線生命週期
    # ------------------------------------------------------------------

    @property
    def is_writer_alive(self) -> bool:
        return self._writer_thread.is_alive()

    @property
    def is_closed(self) -> bool:
        return not self._accepting

    def close(self) -> None:
        """等待已排入的工作完成後關閉連線與執行緒（可重複呼叫）。"""
        with self._state_lock:
            if self._accepting:
                self._accepting = False
                self._queue.put(self._stop_sentinel)
        if self._writer_thread.is_alive():
            self._writer_thread.join(timeout=self.request_timeout)

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _writer_loop(self) -> None:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=self.request_timeout,
                check_same_thread=True,
            )
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {int(self.request_timeout * 1000)}")
            conn.execute("PRAGMA foreign_keys = ON")
            journal_mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(journal_mode).lower() != "wal":
                raise StorageError(f"無法啟用 WAL 模式（目前為 {journal_mode}）")
            conn.executescript(SCHEMA_SQL)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
            self.writer_thread_id = threading.get_ident()
        except BaseException as exc:  # 讓建構端能取得啟動失敗原因
            self._start_error = exc
            if conn is not None:
                conn.close()
            self._ready.set()
            return

        self._ready.set()

        while True:
            item = self._queue.get()
            if item is self._stop_sentinel:
                self._queue.task_done()
                break
            job, future = item
            try:
                result = job(conn)
                conn.commit()
                future.set_result(result)
            except BaseException as exc:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                future.set_exception(exc)
            finally:
                self._queue.task_done()

        try:
            conn.close()
        finally:
            self.writer_thread_id = None

    def _submit(self, job: Callable[[sqlite3.Connection], T]) -> Future[T]:
        with self._state_lock:
            if not self._accepting:
                raise StorageClosedError("資料庫已關閉")
            future: Future[T] = Future()
            self._queue.put((job, future))
        return future

    def _call(self, job: Callable[[sqlite3.Connection], T]) -> T:
        future = self._submit(job)
        try:
            return future.result(timeout=self.request_timeout)
        except TimeoutError as exc:
            raise StorageError("資料庫操作逾時") from exc

    # ------------------------------------------------------------------
    # 寫入：事件
    # ------------------------------------------------------------------

    def create_event(
        self,
        event_id: str,
        start_time: datetime,
        folder_path: str,
        camera_status: str = "unavailable",
    ) -> None:
        if camera_status not in CAMERA_STATUSES:
            raise ValueError(f"不允許的 camera_status：{camera_status}")
        start_iso = to_iso8601(start_time)
        if not event_id:
            raise ValueError("event_id 不可為空")
        if not folder_path:
            raise ValueError("folder_path 不可為空")

        def job(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO events
                    (event_id, start_time, folder_path, camera_status)
                VALUES (?, ?, ?, ?)
                """,
                (event_id, start_iso, folder_path, camera_status),
            )

        self._call(job)

    def finish_event(
        self,
        event_id: str,
        end_time: datetime,
        end_reason: str,
        photo_count: int,
        photo_fail_count: int,
        camera_status: str,
        *,
        folder_path: str | None = None,
    ) -> None:
        """寫入事件結束資訊；計數與狀態是最終值（不是累加）。"""
        if camera_status not in CAMERA_STATUSES:
            raise ValueError(f"不允許的 camera_status：{camera_status}")
        _validate_count(photo_count, "photo_count")
        _validate_count(photo_fail_count, "photo_fail_count")
        if not end_reason:
            raise ValueError("end_reason 不可為空")
        end_iso = to_iso8601(end_time)

        def job(conn: sqlite3.Connection) -> None:
            if folder_path is None:
                cursor = conn.execute(
                    """
                    UPDATE events
                    SET end_time = ?, end_reason = ?, photo_count = ?,
                        photo_fail_count = ?, camera_status = ?
                    WHERE event_id = ?
                    """,
                    (
                        end_iso,
                        end_reason,
                        photo_count,
                        photo_fail_count,
                        camera_status,
                        event_id,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE events
                    SET end_time = ?, end_reason = ?, photo_count = ?,
                        photo_fail_count = ?, camera_status = ?, folder_path = ?
                    WHERE event_id = ?
                    """,
                    (
                        end_iso,
                        end_reason,
                        photo_count,
                        photo_fail_count,
                        camera_status,
                        folder_path,
                        event_id,
                    ),
                )
            if cursor.rowcount != 1:
                raise StorageError(f"找不到事件：{event_id}")

        self._call(job)

    def set_camera_status(self, event_id: str, camera_status: str) -> None:
        if camera_status not in CAMERA_STATUSES:
            raise ValueError(f"不允許的 camera_status：{camera_status}")

        def job(conn: sqlite3.Connection) -> None:
            cursor = conn.execute(
                "UPDATE events SET camera_status = ? WHERE event_id = ?",
                (camera_status, event_id),
            )
            if cursor.rowcount != 1:
                raise StorageError(f"找不到事件：{event_id}")

        self._call(job)

    # ------------------------------------------------------------------
    # 寫入：照片
    # ------------------------------------------------------------------

    def record_photo(
        self,
        event_id: str,
        taken_at: datetime,
        file_path: str,
        is_dark: bool,
        file_size: int,
    ) -> int:
        """新增照片並遞增事件的 photo_count；回傳 photo_id。"""
        if not file_path or Path(file_path).is_absolute():
            raise ValueError("照片 file_path 必須是相對於資料根目錄的路徑")
        _validate_count(file_size, "file_size")
        taken_iso = to_iso8601(taken_at)
        dark_value = 1 if is_dark else 0

        def job(conn: sqlite3.Connection) -> int:
            cursor = conn.execute(
                """
                INSERT INTO photos
                    (event_id, taken_at, file_path, is_dark, file_size, deleted)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (event_id, taken_iso, file_path, dark_value, file_size),
            )
            conn.execute(
                """
                UPDATE events
                SET photo_count = photo_count + 1,
                    camera_status = CASE
                        WHEN camera_status = 'unavailable' THEN 'ok'
                        ELSE camera_status
                    END
                WHERE event_id = ?
                """,
                (event_id,),
            )
            return int(cursor.lastrowid)

        return self._call(job)

    def record_photo_failure(self, event_id: str) -> None:
        def job(conn: sqlite3.Connection) -> None:
            cursor = conn.execute(
                """
                UPDATE events
                SET photo_fail_count = photo_fail_count + 1,
                    camera_status = 'failed'
                WHERE event_id = ?
                """,
                (event_id,),
            )
            if cursor.rowcount != 1:
                raise StorageError(f"找不到事件：{event_id}")

        self._call(job)

    def mark_photo_deleted(self, photo_id: int) -> bool:
        """只設 deleted=1；events 與其他資料保留。"""

        def job(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE photos SET deleted = 1 WHERE photo_id = ?",
                (int(photo_id),),
            )
            return cursor.rowcount > 0

        return self._call(job)

    # ------------------------------------------------------------------
    # 寫入：活動紀錄與輸入統計
    # ------------------------------------------------------------------

    def add_activity(
        self,
        ts: datetime,
        kind: str,
        *,
        event_id: str | None = None,
        process_name: str | None = None,
        window_title: str | None = None,
        detail: str | None = None,
    ) -> int:
        if not kind:
            raise ValueError("kind 不可為空")
        ts_iso = to_iso8601(ts)
        title = _normalise_window_title(window_title)

        def job(conn: sqlite3.Connection) -> int:
            cursor = conn.execute(
                """
                INSERT INTO activity_log
                    (event_id, ts, kind, process_name, window_title, detail)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, ts_iso, kind, process_name, title, detail),
            )
            return int(cursor.lastrowid)

        return self._call(job)

    def upsert_input_bucket(
        self,
        bucket_start: datetime,
        event_id: str,
        key_down_count: int,
        mouse_click_count: int,
        mouse_move_count: int,
    ) -> None:
        _validate_count(key_down_count, "key_down_count")
        _validate_count(mouse_click_count, "mouse_click_count")
        _validate_count(mouse_move_count, "mouse_move_count")
        bucket_iso = to_iso8601(bucket_start)

        def job(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO input_buckets
                    (bucket_start, event_id, key_down_count,
                     mouse_click_count, mouse_move_count)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(event_id, bucket_start) DO UPDATE SET
                    key_down_count = excluded.key_down_count,
                    mouse_click_count = excluded.mouse_click_count,
                    mouse_move_count = excluded.mouse_move_count
                """,
                (
                    bucket_iso,
                    event_id,
                    key_down_count,
                    mouse_click_count,
                    mouse_move_count,
                ),
            )

        self._call(job)

    # ------------------------------------------------------------------
    # 查詢（一樣由寫入執行緒處理，呼叫端不接觸 sqlite3 連線）
    # ------------------------------------------------------------------

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        def job(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            return dict(row) if row is not None else None

        return self._call(job)

    def list_events(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        select_sql = """
            SELECT events.*,
                EXISTS(
                    SELECT 1 FROM activity_log
                    WHERE activity_log.event_id = events.event_id
                      AND activity_log.kind = 'external_device_input'
                ) AS external_device_input
                , EXISTS(
                    SELECT 1 FROM activity_log
                    WHERE activity_log.event_id = events.event_id
                      AND activity_log.kind IN (
                          'external_device_attached',
                          'external_device_detached',
                          'external_device_input'
                      )
                ) AS external_device_activity
            FROM events
        """

        def job(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            if limit is None:
                cursor = conn.execute(
                    select_sql
                    + " ORDER BY events.start_time DESC, events.event_id DESC"
                )
            else:
                cursor = conn.execute(
                    select_sql
                    + " ORDER BY events.start_time DESC, events.event_id DESC"
                    " LIMIT ? OFFSET ?",
                    (int(limit), int(offset)),
                )
            return self._rows(cursor)

        return self._call(job)

    def list_photos(
        self,
        *,
        event_id: str | None = None,
        include_deleted: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if event_id is not None:
            conditions.append("event_id = ?")
            params.append(event_id)
        if not include_deleted:
            conditions.append("deleted = 0")
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        def job(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            sql = (
                "SELECT * FROM photos "
                f"{where_clause} ORDER BY taken_at ASC, photo_id ASC"
            )
            if limit is not None:
                sql += " LIMIT ?"
                params_with_limit = [*params, int(limit)]
            else:
                params_with_limit = params
            return self._rows(conn.execute(sql, params_with_limit))

        return self._call(job)

    def list_activity(
        self,
        *,
        event_id: str | None = None,
        kind: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if event_id is not None:
            conditions.append("event_id = ?")
            params.append(event_id)
        if kind is not None:
            conditions.append("kind = ?")
            params.append(kind)
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        def job(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            sql = (
                "SELECT * FROM activity_log "
                f"{where_clause} ORDER BY ts ASC, id ASC"
            )
            if limit is not None:
                sql += " LIMIT ?"
                params_with_limit = [*params, int(limit)]
            else:
                params_with_limit = params
            return self._rows(conn.execute(sql, params_with_limit))

        return self._call(job)

    def list_external_device_activity(
        self,
        local_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        """外接裝置接入、斷開或新裝置輸入的活動，依時間排序。"""
        conditions = [
            "kind IN ('external_device_attached', "
            "'external_device_detached', 'external_device_input')"
        ]
        params: list[Any] = []
        if local_date is not None:
            day = (
                local_date.isoformat()
                if isinstance(local_date, date)
                else str(local_date)
            )
            conditions.append("substr(ts, 1, 10) = ?")
            params.append(day)
        where_clause = " AND ".join(conditions)

        def job(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            return self._rows(
                conn.execute(
                    "SELECT * FROM activity_log "
                    f"WHERE {where_clause} ORDER BY ts ASC, id ASC",
                    params,
                )
            )

        return self._call(job)

    def list_input_buckets(self, event_id: str) -> list[dict[str, Any]]:
        def job(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            cursor = conn.execute(
                """
                SELECT * FROM input_buckets
                WHERE event_id = ?
                ORDER BY bucket_start ASC
                """,
                (event_id,),
            )
            return self._rows(cursor)

        return self._call(job)

    def count_photos_taken_on(self, local_date: date | str) -> int:
        """依照片 taken_at 字串的本地日期前 10 碼計數（包含已標記刪除者）。"""
        day = local_date.isoformat() if isinstance(local_date, date) else str(local_date)

        def job(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM photos WHERE substr(taken_at, 1, 10) = ?",
                (day,),
            ).fetchone()
            return int(row["total"])

        return self._call(job)

    def count_events_started_on(self, local_date: date | str) -> int:
        day = local_date.isoformat() if isinstance(local_date, date) else str(local_date)

        def job(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM events WHERE substr(start_time, 1, 10) = ?",
                (day,),
            ).fetchone()
            return int(row["total"])

        return self._call(job)
