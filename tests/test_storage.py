from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta

import pytest

from clock import to_iso8601
from storage import Storage, StorageClosedError, default_event_folder
from tests.helpers import TAIPEI

T0 = datetime(2026, 12, 16, 22, 10, 0, tzinfo=TAIPEI)


def test_storage_creates_required_schema_indexes_and_wal(tmp_path):
    db_path = tmp_path / "Database" / "sentinel.db"
    storage = Storage(db_path)
    try:
        conn = sqlite3.connect(db_path)
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert mode.lower() == "wal"
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            assert {"events", "photos", "activity_log", "input_buckets"} <= tables
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                )
            }
            assert {
                "idx_events_start_time",
                "idx_photos_event_id",
                "idx_activity_log_ts",
            } <= indexes

            def columns(table: str) -> list[str]:
                return [
                    row[1]
                    for row in conn.execute(f"PRAGMA table_info({table})")
                ]

            assert columns("events") == [
                "event_id",
                "start_time",
                "end_time",
                "end_reason",
                "photo_count",
                "photo_fail_count",
                "camera_status",
                "folder_path",
            ]
            assert columns("photos") == [
                "photo_id",
                "event_id",
                "taken_at",
                "file_path",
                "is_dark",
                "file_size",
                "deleted",
            ]
            assert columns("activity_log") == [
                "id",
                "event_id",
                "ts",
                "kind",
                "process_name",
                "window_title",
                "detail",
            ]
            assert columns("input_buckets") == [
                "bucket_start",
                "event_id",
                "key_down_count",
                "mouse_click_count",
                "mouse_move_count",
            ]
            photo_info = {
                row[1]: row for row in conn.execute("PRAGMA table_info(photos)")
            }
            assert photo_info["deleted"][4] == "0"
        finally:
            conn.close()
    finally:
        storage.close()


def test_writes_use_the_writer_thread_and_commit_immediately(tmp_path):
    db_path = tmp_path / "sentinel.db"
    main_thread_id = threading.get_ident()
    storage = Storage(db_path)
    try:
        assert storage.writer_thread_id is not None
        assert storage.writer_thread_id != main_thread_id
        storage.create_event("evt-1", T0, "Photos/2026-12-16/Event_1")
        assert storage.is_writer_alive

        # 另一個獨立連線（不是 storage 的連線）必須立即看到已 commit 的資料。
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT event_id, start_time, end_time, photo_count FROM events"
            ).fetchone()
            assert row == ("evt-1", to_iso8601(T0), None, 0)
        finally:
            conn.close()

        storage.add_activity(T0, "sentinel_armed")
        conn = sqlite3.connect(db_path)
        try:
            assert conn.execute("SELECT COUNT(*) FROM activity_log").fetchone()[0] == 1
        finally:
            conn.close()
    finally:
        storage.close()

    assert storage.writer_thread_id is None
    assert storage.is_writer_alive is False
    with pytest.raises(StorageClosedError):
        storage.list_events()
    # close 可重複呼叫。
    storage.close()


def test_event_photo_activity_and_bucket_round_trip(tmp_path):
    storage = Storage(tmp_path / "Database" / "sentinel.db")
    try:
        folder = default_event_folder(T0)
        assert folder == "Photos/2026-12-16/Event_20261216_221000"
        with pytest.raises(ValueError):
            default_event_folder(datetime(2026, 1, 1, 0, 0, 0))

        storage.create_event("evt-1", T0, folder)
        event = storage.get_event("evt-1")
        assert event is not None
        assert event["start_time"] == "2026-12-16T22:10:00.000+08:00"
        assert event["end_time"] is None
        assert event["end_reason"] is None
        assert event["photo_count"] == 0
        assert event["photo_fail_count"] == 0
        assert event["camera_status"] == "unavailable"
        assert event["folder_path"] == folder

        photo1_path = f"{folder}/20261216_221002_123.jpg"
        photo_id = storage.record_photo(
            "evt-1",
            T0 + timedelta(seconds=2),
            photo1_path,
            True,
            123_456,
        )
        assert photo_id == 1
        event = storage.get_event("evt-1")
        assert event["photo_count"] == 1
        assert event["camera_status"] == "ok"

        storage.record_photo_failure("evt-1")
        event = storage.get_event("evt-1")
        assert event["photo_count"] == 1
        assert event["photo_fail_count"] == 1
        assert event["camera_status"] == "failed"

        photo_id_2 = storage.record_photo(
            "evt-1",
            T0 + timedelta(seconds=12),
            f"{folder}/20261216_221012_456.jpg",
            False,
            200_000,
        )
        assert photo_id_2 == 2
        event = storage.get_event("evt-1")
        assert event["photo_count"] == 2
        # 失敗過的事件，camera_status 保持 failed。
        assert event["camera_status"] == "failed"

        end_time = T0 + timedelta(seconds=30)
        storage.finish_event(
            "evt-1",
            end_time,
            "inactive_timeout",
            2,
            1,
            "failed",
        )
        event = storage.get_event("evt-1")
        assert event["end_time"] == to_iso8601(end_time)
        assert event["end_reason"] == "inactive_timeout"
        assert event["photo_count"] == 2
        assert event["photo_fail_count"] == 1
        assert event["camera_status"] == "failed"

        storage.add_activity(T0 + timedelta(seconds=1), "sentinel_armed")
        storage.add_activity(
            T0 + timedelta(seconds=2),
            "foreground_change",
            event_id="evt-1",
            process_name="chrome.exe",
            window_title="長" * 250,
        )
        activities = storage.list_activity()
        assert len(activities) == 2
        assert activities[0]["kind"] == "sentinel_armed"
        assert activities[0]["event_id"] is None
        assert activities[0]["window_title"] is None
        assert activities[1]["process_name"] == "chrome.exe"
        assert len(activities[1]["window_title"]) == 200
        assert len(storage.list_activity(event_id="evt-1")) == 1
        assert len(storage.list_activity(kind="sentinel_armed")) == 1

        storage.upsert_input_bucket(T0, "evt-1", 1, 2, 3)
        storage.upsert_input_bucket(T0, "evt-1", 5, 0, 1)
        storage.upsert_input_bucket(
            T0 + timedelta(seconds=30), "evt-1", 0, 0, 4
        )
        buckets = storage.list_input_buckets("evt-1")
        assert len(buckets) == 2
        assert buckets[0]["bucket_start"] == to_iso8601(T0)
        assert buckets[0]["key_down_count"] == 5
        assert buckets[0]["mouse_click_count"] == 0
        assert buckets[0]["mouse_move_count"] == 1
        assert buckets[1]["bucket_start"] == to_iso8601(
            T0 + timedelta(seconds=30)
        )
        assert buckets[1]["mouse_move_count"] == 4

        photos = storage.list_photos(event_id="evt-1")
        assert [row["photo_id"] for row in photos] == [photo_id, photo_id_2]
        assert photos[0]["is_dark"] == 1
        assert photos[0]["file_path"] == photo1_path
        assert photos[0]["deleted"] == 0

        assert storage.count_photos_taken_on(T0.date()) == 2
        assert storage.count_events_started_on(T0.date()) == 1
        assert storage.count_events_started_on(T0.date().replace(day=17)) == 0

        assert storage.mark_photo_deleted(photo_id) is True
        assert storage.mark_photo_deleted(999_999) is False
        assert len(storage.list_photos(event_id="evt-1")) == 1
        with_deleted = storage.list_photos(
            event_id="evt-1", include_deleted=True
        )
        assert len(with_deleted) == 2
        assert with_deleted[0]["deleted"] == 1
        # 刪除照片不影響 events 的 photo_count。
        assert storage.get_event("evt-1")["photo_count"] == 2
        assert storage.count_photos_taken_on(T0.date()) == 2
    finally:
        storage.close()


def test_list_events_returns_newest_first(tmp_path):
    storage = Storage(tmp_path / "sentinel.db")
    try:
        start1 = T0
        start2 = T0 + timedelta(minutes=5)
        storage.create_event("older", start1, "Photos/2026-12-16/Event_older")
        storage.create_event("newer", start2, "Photos/2026-12-16/Event_newer")
        events = storage.list_events()
        assert [event["event_id"] for event in events] == ["newer", "older"]
        assert [event["event_id"] for event in storage.list_events(limit=1)] == [
            "newer"
        ]
        assert [
            event["event_id"] for event in storage.list_events(limit=1, offset=1)
        ] == ["older"]
    finally:
        storage.close()


def test_list_events_flags_external_device_input(tmp_path):
    storage = Storage(tmp_path / "sentinel.db")
    try:
        storage.create_event("evt-external", T0, "Photos/2026-12-16/Event_external")
        storage.create_event(
            "evt-attached",
            T0 + timedelta(minutes=5),
            "Photos/2026-12-16/Event_attached",
        )
        initial = {event["event_id"]: event for event in storage.list_events()}
        assert initial["evt-external"]["external_device_input"] == 0
        assert initial["evt-external"]["external_device_activity"] == 0

        storage.add_activity(
            T0,
            "external_device_input",
            event_id="evt-external",
            detail="開啟哨兵後才接入的鍵盤輸入",
        )
        storage.add_activity(
            T0,
            "external_device_attached",
            event_id="evt-attached",
            detail="USB 隨身碟（USBSTOR）",
        )
        storage.add_activity(
            T0 + timedelta(days=1),
            "external_device_detached",
            event_id=None,
            detail="滑鼠（Mouse）",
        )
        events = {event["event_id"]: event for event in storage.list_events()}
        assert events["evt-external"]["external_device_input"] == 1
        assert events["evt-external"]["external_device_activity"] == 1
        assert events["evt-attached"]["external_device_input"] == 0
        assert events["evt-attached"]["external_device_activity"] == 1
        assert (
            storage.list_events(limit=1, offset=0)[0]["external_device_activity"]
            == 1
        )

        same_day = storage.list_external_device_activity(T0.date())
        assert [row["kind"] for row in same_day] == [
            "external_device_input",
            "external_device_attached",
        ]
        assert [row["detail"] for row in same_day] == [
            "開啟哨兵後才接入的鍵盤輸入",
            "USB 隨身碟（USBSTOR）",
        ]
    finally:
        storage.close()


def test_validation_and_foreign_key_errors_do_not_break_writer(tmp_path):
    storage = Storage(tmp_path / "sentinel.db")
    try:
        with pytest.raises(ValueError):
            storage.create_event(
                "evt", T0, "Photos/2026-12-16/Event_evt", camera_status="weird"
            )
        with pytest.raises(ValueError):
            storage.record_photo("evt", T0, "C:/outside.jpg", False, 10)
        with pytest.raises(ValueError):
            storage.add_activity(T0, "")
        with pytest.raises(ValueError):
            storage.upsert_input_bucket(T0, "evt", -1, 0, 0)

        with pytest.raises(sqlite3.IntegrityError):
            storage.record_photo(
                "missing", T0, "Photos/2026-12-16/Event_x/missing.jpg", False, 10
            )
        with pytest.raises(sqlite3.IntegrityError):
            storage.upsert_input_bucket(T0, "missing", 1, 1, 1)

        # 交易已 rollback，後續正常寫入仍可成功。
        storage.create_event("evt-ok", T0, "Photos/2026-12-16/Event_ok")
        assert storage.get_event("evt-ok") is not None
        assert storage.list_photos() == []
    finally:
        storage.close()


def test_unicode_database_and_photo_paths(tmp_path):
    root = tmp_path / "使用者_測試資料"
    db_path = root / "Database" / "sentinel.db"
    folder = "Photos/2026-12-16/Event_測試"
    photo_path = f"{folder}/照片_測試.jpg"
    with Storage(db_path) as storage:
        assert db_path.is_file()
        storage.create_event("事件_1", T0, folder)
        storage.record_photo(
            "事件_1", T0, photo_path, False, 321
        )
        activity_id = storage.add_activity(
            T0,
            "foreground_change",
            event_id="事件_1",
            process_name="記事本.exe",
            window_title="繁體中文標題",
        )
        assert activity_id == 1
        event = storage.get_event("事件_1")
        assert event is not None
        assert event["folder_path"] == folder
        photo = storage.list_photos(event_id="事件_1")[0]
        assert photo["file_path"] == photo_path
        activity = storage.list_activity()[0]
        assert activity["window_title"] == "繁體中文標題"
        assert storage.mark_photo_deleted(photo["photo_id"]) is True


def test_concurrent_writers_are_serialised_by_the_writer_thread(tmp_path):
    storage = Storage(tmp_path / "sentinel.db")
    try:
        storage.create_event("evt", T0, "Photos/2026-12-16/Event_evt")
        errors: list[BaseException] = []

        def worker(worker_id: int) -> None:
            try:
                for index in range(5):
                    storage.add_activity(
                        T0,
                        "foreground_change",
                        event_id="evt",
                        process_name=f"proc-{worker_id}",
                        detail=str(index),
                    )
            except BaseException as exc:  # pragma: no cover - 失敗時顯示原因
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(worker_id,))
            for worker_id in range(4)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        assert len(storage.list_activity()) == 20
        assert storage.writer_thread_id != threading.get_ident()
    finally:
        storage.close()
