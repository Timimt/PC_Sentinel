from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from retention import (
    CleanupReport,
    UnsafePhotoPathError,
    cleanup_expired_photos,
    is_path_within_photos_root,
    safe_delete_photo,
)
from storage import Storage
from tests.helpers import TAIPEI, FakeClock


def _make_root(tmp_path):
    root = tmp_path / "PC_Sentinel"
    photos_root = root / "Photos"
    photos_root.mkdir(parents=True)
    return root, photos_root


def _add_photo_with_file(
    storage: Storage,
    root,
    event_id: str,
    taken_at: datetime,
    relative_path: str,
    content: bytes = b"jpeg-data",
) -> tuple[int, object]:
    full_path = root / relative_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_bytes(content)
    photo_id = storage.record_photo(
        event_id, taken_at, relative_path, False, len(content)
    )
    return photo_id, full_path


def test_delete_path_outside_photos_root_is_rejected(tmp_path):
    root, photos_root = _make_root(tmp_path)
    outside = root / "important.txt"
    outside.write_text("keep", encoding="utf-8")

    with pytest.raises(UnsafePhotoPathError):
        safe_delete_photo(outside, photos_root)
    assert outside.exists()
    assert is_path_within_photos_root(outside, photos_root) is False

    # 名稱相似的兄弟資料夾也不能通過。
    sibling = root / "Photos_backup" / "old.jpg"
    sibling.parent.mkdir()
    sibling.write_bytes(b"keep")
    with pytest.raises(UnsafePhotoPathError):
        safe_delete_photo(sibling, photos_root)
    assert sibling.exists()

    # Photos 根目錄本身、目錄都不得刪除。
    with pytest.raises(UnsafePhotoPathError):
        safe_delete_photo(photos_root, photos_root)
    subdir = photos_root / "2026-12-16"
    subdir.mkdir()
    with pytest.raises(UnsafePhotoPathError):
        safe_delete_photo(subdir, photos_root)
    assert subdir.is_dir()

    inside = photos_root / "2026-12-16" / "Expired" / "photo.jpg"
    inside.parent.mkdir(parents=True)
    inside.write_bytes(b"old")
    assert is_path_within_photos_root(inside, photos_root) is True
    assert safe_delete_photo(inside, photos_root) is True
    assert not inside.exists()
    # 已不存在的合法路徑回傳 False，不丟例外。
    assert safe_delete_photo(inside, photos_root) is False


def test_cleanup_rejects_photo_records_pointing_outside_photos_root(tmp_path):
    root, photos_root = _make_root(tmp_path)
    clock = FakeClock()
    outside = root / "victim.txt"
    outside.write_text("do not delete", encoding="utf-8")
    db_path = root / "Database" / "sentinel.db"

    with Storage(db_path) as storage:
        storage.create_event("evt", clock.now(), "Photos/2026-08-01/Event_old")
        old_time = clock.now() - timedelta(days=120)
        # 惡意或錯誤的相對路徑：解析後在 Photos 根目錄之外。
        bad_id = storage.record_photo(
            "evt", old_time, "../victim.txt", False, 14
        )
        report = cleanup_expired_photos(
            storage,
            root_dir=root,
            photos_root=photos_root,
            clock=clock,
            retention_days=90,
        )
        assert report.examined == 1
        assert report.removed_files == 0
        assert report.marked_deleted == 0
        assert [photo_id for photo_id, _reason in report.rejected] == [bad_id]
        assert outside.exists()
        assert storage.get_event("evt") is not None
        row = storage.list_photos(include_deleted=True)[0]
        assert row["deleted"] == 0


def test_cleanup_expired_photos_uses_fake_clock_and_keeps_history(tmp_path):
    root, photos_root = _make_root(tmp_path)
    clock = FakeClock(wall=datetime(2026, 12, 16, 12, 0, 0, tzinfo=TAIPEI))
    db_path = root / "Database" / "sentinel.db"
    old_taken = clock.now() - timedelta(days=100)
    boundary_taken = clock.now() - timedelta(days=90)
    recent_taken = clock.now() - timedelta(days=10)

    with Storage(db_path) as storage:
        storage.create_event(
            "evt-old",
            old_taken - timedelta(minutes=1),
            "Photos/2026-09-07/Event_old",
        )
        storage.add_activity(old_taken, "sentinel_armed")
        old_id, old_path = _add_photo_with_file(
            storage, root, "evt-old", old_taken,
            "Photos/2026-09-07/Event_old/old.jpg",
        )
        recent_id, recent_path = _add_photo_with_file(
            storage, root, "evt-old", recent_taken,
            "Photos/2026-12-06/Event_recent/recent.jpg",
        )
        boundary_id, boundary_path = _add_photo_with_file(
            storage, root, "evt-old", boundary_taken,
            "Photos/2026-09-17/Event_boundary/boundary.jpg",
        )
        report = cleanup_expired_photos(
            storage,
            root_dir=root,
            clock=clock,
            retention_days=90,
        )

        assert isinstance(report, CleanupReport)
        assert report.examined == 1
        assert report.removed_files == 1
        assert report.already_missing == 0
        assert report.marked_deleted == 1
        assert report.rejected == []
        assert report.failed == []
        assert not old_path.exists()
        assert recent_path.exists()
        # 剛好滿 90 天不算「超過」，保留。
        assert boundary_path.exists()

        rows = {
            row["photo_id"]: row
            for row in storage.list_photos(include_deleted=True)
        }
        assert rows[old_id]["deleted"] == 1
        assert rows[recent_id]["deleted"] == 0
        assert rows[boundary_id]["deleted"] == 0
        # events 與 activity_log 保留。
        assert storage.get_event("evt-old") is not None
        assert len(storage.list_activity()) == 1

        # 把假時鐘往前推 90 天，原本未到期的兩張現在都超過期限。
        clock.advance(90 * 24 * 60 * 60)
        report2 = cleanup_expired_photos(
            storage,
            root_dir=root,
            clock=clock,
            retention_days=90,
        )
        assert report2.examined == 2
        assert report2.removed_files == 2
        assert report2.marked_deleted == 2
        assert not recent_path.exists()
        assert not boundary_path.exists()
        rows = {
            row["photo_id"]: row
            for row in storage.list_photos(include_deleted=True)
        }
        assert all(row["deleted"] == 1 for row in rows.values())
        assert storage.get_event("evt-old") is not None
        assert len(storage.list_activity()) == 1

        # 已標記刪除的照片不再是清理候選。
        report3 = cleanup_expired_photos(
            storage,
            root_dir=root,
            clock=clock,
            retention_days=90,
        )
        assert report3.examined == 0
        assert report3.marked_deleted == 0


def test_cleanup_marks_missing_file_deleted_without_error(tmp_path):
    root, photos_root = _make_root(tmp_path)
    clock = FakeClock()
    db_path = root / "Database" / "sentinel.db"
    with Storage(db_path) as storage:
        storage.create_event("evt", clock.now(), "Photos/old/Event_x")
        photo_id = storage.record_photo(
            "evt",
            clock.now() - timedelta(days=200),
            "Photos/old/Event_x/already-gone.jpg",
            False,
            10,
        )
        report = cleanup_expired_photos(
            storage,
            root_dir=root,
            clock=clock,
            retention_days=90,
        )
        assert report.examined == 1
        assert report.removed_files == 0
        assert report.already_missing == 1
        assert report.marked_deleted == 1
        row = storage.list_photos(include_deleted=True)[0]
        assert row["photo_id"] == photo_id
        assert row["deleted"] == 1


@pytest.mark.parametrize("retention_days", [None, 0])
def test_permanent_retention_never_deletes(tmp_path, retention_days):
    root, _photos_root = _make_root(tmp_path)
    clock = FakeClock()
    db_path = root / "Database" / "sentinel.db"
    with Storage(db_path) as storage:
        storage.create_event("evt", clock.now(), "Photos/old/Event_x")
        photo_id, path = _add_photo_with_file(
            storage,
            root,
            "evt",
            clock.now() - timedelta(days=2000),
            "Photos/old/Event_x/permanent.jpg",
        )
        report = cleanup_expired_photos(
            storage,
            root_dir=root,
            clock=clock,
            retention_days=retention_days,
        )
        assert report.examined == 0
        assert report.marked_deleted == 0
        assert path.exists()
        row = storage.list_photos(include_deleted=True)[0]
        assert row["photo_id"] == photo_id
        assert row["deleted"] == 0
