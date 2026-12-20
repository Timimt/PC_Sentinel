"""保存期限清理與照片路徑安全檢查。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from clock import Clock, parse_iso8601

if TYPE_CHECKING:
    from storage import Storage


class UnsafePhotoPathError(ValueError):
    """路徑不在 Photos 根目錄之下，拒絕刪除。"""


def is_path_within_photos_root(
    file_path: str | Path,
    photos_root: str | Path,
) -> bool:
    """解析符號連結後，判斷檔案是否嚴格位於 Photos 根目錄之下。"""
    try:
        candidate = Path(file_path).resolve(strict=False)
        root = Path(photos_root).resolve(strict=False)
    except OSError:
        return False

    candidate_text = os.path.normcase(str(candidate))
    root_text = os.path.normcase(str(root))
    if candidate_text == root_text:
        return False
    try:
        return os.path.commonpath([candidate_text, root_text]) == root_text
    except ValueError:
        # Windows 不同磁碟機沒有共同路徑。
        return False


def safe_delete_photo(file_path: str | Path, photos_root: str | Path) -> bool:
    """驗證後刪除單一照片檔。

    回傳 True 表示已刪除；False 表示檔案本來就不存在。路徑不在根目錄之下、
    或指向資料夾時丟出 UnsafePhotoPathError，不執行刪除。
    """
    if not is_path_within_photos_root(file_path, photos_root):
        raise UnsafePhotoPathError(f"拒絕刪除 Photos 根目錄以外的路徑：{file_path}")
    target = Path(file_path)
    if target.is_dir():
        raise UnsafePhotoPathError(f"拒絕刪除資料夾：{file_path}")
    try:
        os.remove(target)
    except FileNotFoundError:
        return False
    return True


@dataclass(slots=True)
class CleanupReport:
    examined: int = 0
    removed_files: int = 0
    already_missing: int = 0
    marked_deleted: int = 0
    rejected: list[tuple[int, str]] = field(default_factory=list)
    failed: list[tuple[int, str]] = field(default_factory=list)


def cleanup_expired_photos(
    storage: Storage,
    *,
    root_dir: str | Path,
    photos_root: str | Path | None = None,
    clock: Clock,
    retention_days: int | None,
) -> CleanupReport:
    """刪除超過保存期限的照片檔，並把 photos.deleted 設為 1。

    * ``retention_days`` 為 None（或 0）代表永久保存，不清理。
    * 期限以 ``clock.now()`` 減去保留天數為準；tests 可注入假時鐘。
    * 只處理 photos.deleted = 0 的資料；events 與 activity_log 一律保留。
    * 每個檔案先驗證位於 photos_root 之下才刪除；拒絕或失敗時不改
      deleted 欄位。
    """
    report = CleanupReport()
    if retention_days is None or retention_days == 0:
        return report
    if retention_days < 0:
        raise ValueError("retention_days 不可為負數")

    cutoff = clock.now() - timedelta(days=retention_days)
    root = Path(root_dir)
    photos_path = Path(photos_root) if photos_root is not None else root / "Photos"
    candidates = storage.list_photos(include_deleted=False)

    for row in candidates:
        try:
            taken_at = parse_iso8601(row["taken_at"])
        except (TypeError, ValueError) as exc:
            report.failed.append((int(row["photo_id"]), f"拍攝時間格式錯誤：{exc}"))
            continue
        if taken_at >= cutoff:
            continue

        report.examined += 1
        photo_id = int(row["photo_id"])
        file_path = row["file_path"]
        full_path = root / file_path

        if not is_path_within_photos_root(full_path, photos_path):
            report.rejected.append((photo_id, str(file_path)))
            continue

        try:
            removed = safe_delete_photo(full_path, photos_path)
        except UnsafePhotoPathError:
            report.rejected.append((photo_id, str(file_path)))
            continue
        except OSError as exc:
            report.failed.append((photo_id, str(exc)))
            continue

        if removed:
            report.removed_files += 1
        else:
            report.already_missing += 1

        try:
            if storage.mark_photo_deleted(photo_id):
                report.marked_deleted += 1
        except Exception as exc:  # 檔案已刪除，但資料庫標記失敗，下次可重試
            report.failed.append((photo_id, f"無法標記已刪除：{exc}"))

    return report


def _delete_photo_rows(
    storage: Storage,
    *,
    root_dir: str | Path,
    photos_root: str | Path,
    rows: list[dict],
) -> CleanupReport:
    """刪除指定照片資料列對應的檔案，並把 photos.deleted 設為 1。"""
    report = CleanupReport()
    root = Path(root_dir)
    photos_path = Path(photos_root)
    for row in rows:
        report.examined += 1
        photo_id = int(row["photo_id"])
        file_path = row["file_path"]
        full_path = root / file_path
        if not is_path_within_photos_root(full_path, photos_path):
            report.rejected.append((photo_id, str(file_path)))
            continue
        try:
            removed = safe_delete_photo(full_path, photos_path)
        except UnsafePhotoPathError:
            report.rejected.append((photo_id, str(file_path)))
            continue
        except OSError as exc:
            report.failed.append((photo_id, str(exc)))
            continue
        if removed:
            report.removed_files += 1
        else:
            report.already_missing += 1
        try:
            if storage.mark_photo_deleted(photo_id):
                report.marked_deleted += 1
        except Exception as exc:
            report.failed.append((photo_id, f"無法標記已刪除：{exc}"))
    return report


def _parse_target_date(local_date: date | str) -> date:
    if isinstance(local_date, datetime):
        return local_date.date()
    if isinstance(local_date, date):
        return local_date
    return date.fromisoformat(str(local_date))


def delete_photos_for_date(
    storage: Storage,
    *,
    root_dir: str | Path,
    photos_root: str | Path | None = None,
    local_date: date | str,
) -> CleanupReport:
    """手動刪除某一天的照片（以 taken_at 的本地日期判斷），保留紀錄。"""
    target_date = _parse_target_date(local_date)
    root = Path(root_dir)
    photos_path = Path(photos_root) if photos_root is not None else root / "Photos"
    report = CleanupReport()
    rows: list[dict] = []
    for row in storage.list_photos(include_deleted=False):
        try:
            taken_at = parse_iso8601(row["taken_at"])
        except (TypeError, ValueError) as exc:
            report.failed.append(
                (int(row["photo_id"]), f"拍攝時間格式錯誤：{exc}")
            )
            continue
        if taken_at.date() == target_date:
            rows.append(row)
    partial = _delete_photo_rows(
        storage,
        root_dir=root,
        photos_root=photos_path,
        rows=rows,
    )
    report.examined += partial.examined
    report.removed_files += partial.removed_files
    report.already_missing += partial.already_missing
    report.marked_deleted += partial.marked_deleted
    report.rejected.extend(partial.rejected)
    report.failed.extend(partial.failed)
    return report


def delete_all_photos(
    storage: Storage,
    *,
    root_dir: str | Path,
    photos_root: str | Path | None = None,
) -> CleanupReport:
    """手動刪除全部未標記刪除的照片檔，保留事件與活動紀錄。"""
    root = Path(root_dir)
    photos_path = Path(photos_root) if photos_root is not None else root / "Photos"
    return _delete_photo_rows(
        storage,
        root_dir=root,
        photos_root=photos_path,
        rows=storage.list_photos(include_deleted=False),
    )


def count_active_photos_for_date(
    storage: Storage,
    local_date: date | str,
) -> int:
    """回傳某一天尚未刪除的照片數（不解讀檔案）。"""
    target_date = _parse_target_date(local_date)
    count = 0
    for row in storage.list_photos(include_deleted=False):
        try:
            if parse_iso8601(row["taken_at"]).date() == target_date:
                count += 1
        except (TypeError, ValueError):
            continue
    return count


def count_all_active_photos(storage: Storage) -> int:
    return len(storage.list_photos(include_deleted=False))
