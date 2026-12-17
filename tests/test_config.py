from __future__ import annotations

import json

import pytest

from config import (
    ConfigStore,
    app_data_root,
    photos_dir_warning_reasons,
    sanitize_config,
)


def test_defaults_follow_localappdata_environment(tmp_path):
    local = tmp_path / "Local App Data"
    env = {"LOCALAPPDATA": str(local), "USERPROFILE": str(tmp_path / "home")}
    store = ConfigStore(environ=env)

    assert app_data_root(env) == local / "PC_Sentinel"
    assert store.root_dir == local / "PC_Sentinel"
    config = store.load()
    assert config == store.defaults()
    assert config.camera_index == 0
    assert config.capture_interval_sec == 10
    assert config.inactivity_timeout_sec == 30
    assert config.daily_photo_limit == 1000
    assert config.retention_days == 90
    assert config.record_window_title is True
    assert config.notify_on_event_start is True
    assert config.autostart is True
    assert config.toggle_hotkey == "Ctrl+Alt+S"
    assert config.photos_dir == str(local / "PC_Sentinel" / "Photos")


def test_missing_localappdata_is_an_error():
    with pytest.raises(RuntimeError):
        app_data_root({})


def test_save_and_load_round_trip_with_unicode_path(tmp_path):
    root = tmp_path / "PC_Sentinel_資料"
    photos = tmp_path / "照片_測試"
    store = ConfigStore(root)
    config = store.defaults()
    config.camera_index = 2
    config.capture_interval_sec = 20
    config.inactivity_timeout_sec = 45
    config.daily_photo_limit = 0
    config.retention_days = None
    config.record_window_title = False
    config.notify_on_event_start = False
    config.autostart = False
    config.toggle_hotkey = "Ctrl+Shift+H"
    config.photos_dir = str(photos)

    saved = store.save(config)
    assert saved == config
    assert store.config_path.is_file()
    raw_text = store.config_path.read_text(encoding="utf-8")
    assert "照片_測試" in raw_text
    raw = json.loads(raw_text)
    assert raw["daily_photo_limit"] == 0
    assert raw["retention_days"] is None
    assert raw["toggle_hotkey"] == "Ctrl+Shift+H"
    assert raw["photos_dir"] == str(photos)
    assert store.load() == config

    # 重新建立 store 也讀到相同設定。
    assert ConfigStore(root).load() == config


def test_load_or_create_only_creates_when_missing(tmp_path):
    store = ConfigStore(tmp_path / "FirstRun")
    assert store.load() == store.defaults()
    assert not store.config_path.exists()

    created = store.load_or_create()
    assert created == store.defaults()
    assert store.config_path.is_file()

    config = store.load()
    config.capture_interval_sec = 25
    store.save(config)
    assert store.load_or_create().capture_interval_sec == 25


@pytest.mark.parametrize("content", ["{broken", "[]", "null"])
def test_corrupt_config_falls_back_to_defaults(tmp_path, content):
    store = ConfigStore(tmp_path / "PC_Sentinel")
    store.root_dir.mkdir(parents=True)
    store.config_path.write_text(content, encoding="utf-8")
    assert store.load() == store.defaults()


def test_out_of_range_and_invalid_values_are_normalised(tmp_path):
    store = ConfigStore(tmp_path / "PC_Sentinel")
    values = sanitize_config(
        {
            "camera_index": 99,
            "capture_interval_sec": 1,
            "inactivity_timeout_sec": 500,
            "daily_photo_limit": -3,
            "retention_days": 60,
            "record_window_title": "yes",
            "notify_on_event_start": 0,
            "autostart": None,
            "photos_dir": "MyPhotos",
            "unknown_key": "ignored",
        },
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert values.camera_index == 3
    assert values.capture_interval_sec == 5
    assert values.inactivity_timeout_sec == 120
    assert values.daily_photo_limit == 1000
    assert values.retention_days == 90
    assert values.record_window_title is True
    assert values.notify_on_event_start is True
    assert values.autostart is True
    assert values.photos_dir == str(store.root_dir / "MyPhotos")


def test_toggle_hotkey_sanitize_legacy_empty_disabled_and_invalid(tmp_path):
    store = ConfigStore(tmp_path / "PC_Sentinel")

    # 舊設定的 config.json 沒有 toggle_hotkey：升級後使用預設快捷鍵。
    legacy = sanitize_config(
        {},
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert legacy.toggle_hotkey == "Ctrl+Alt+S"

    configured = sanitize_config(
        {"toggle_hotkey": " meta + shift + h "},
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert configured.toggle_hotkey == "Shift+Win+H"

    disabled = sanitize_config(
        {"toggle_hotkey": ""},
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert disabled.toggle_hotkey == ""
    disabled_null = sanitize_config(
        {"toggle_hotkey": None},
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert disabled_null.toggle_hotkey == ""

    invalid = sanitize_config(
        {"toggle_hotkey": "S"},
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert invalid.toggle_hotkey == "Ctrl+Alt+S"

    high = sanitize_config(
        {
            "capture_interval_sec": 999,
            "inactivity_timeout_sec": 1,
            "daily_photo_limit": 0,
            "retention_days": None,
        },
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert high.capture_interval_sec == 60
    assert high.inactivity_timeout_sec == 10
    assert high.daily_photo_limit == 0
    assert high.retention_days is None

    valid_edges = sanitize_config(
        {
            "camera_index": True,
            "capture_interval_sec": "abc",
            "inactivity_timeout_sec": "45",
            "daily_photo_limit": "7",
            "retention_days": 180,
            "autostart": False,
            "photos_dir": "",
        },
        default_photos_dir=store.default_photos_dir,
        root_dir=store.root_dir,
    )
    assert valid_edges.camera_index == 0
    assert valid_edges.capture_interval_sec == 10
    assert valid_edges.inactivity_timeout_sec == 45
    assert valid_edges.daily_photo_limit == 7
    assert valid_edges.retention_days == 180
    assert valid_edges.autostart is False
    assert valid_edges.photos_dir == str(store.default_photos_dir)

    # 0 也視為永久（JSON 正式輸出為 null）。
    assert (
        sanitize_config(
            {"retention_days": 0},
            default_photos_dir=store.default_photos_dir,
            root_dir=store.root_dir,
        ).retention_days
        is None
    )


def test_photos_dir_warnings_for_onedrive_and_common_folders(tmp_path):
    env = {
        "OneDrive": str(tmp_path / "OneDrive"),
        "USERPROFILE": str(tmp_path / "home"),
    }
    onedrive_reasons = photos_dir_warning_reasons(
        tmp_path / "OneDrive" / "PC_Sentinel" / "Photos", env
    )
    assert len(onedrive_reasons) == 1
    assert "OneDrive" in onedrive_reasons[0]

    for folder, keyword in (
        ("Documents", "文件"),
        ("Pictures", "圖片"),
        ("Desktop", "桌面"),
    ):
        reasons = photos_dir_warning_reasons(
            tmp_path / "home" / folder / "PC_Sentinel", env
        )
        assert len(reasons) == 1
        assert keyword in reasons[0]

    # 名稱相似但不在指定資料夾之下，不應誤報。
    assert photos_dir_warning_reasons(tmp_path / "home" / "Pictures_Other", env) == []
    assert photos_dir_warning_reasons(tmp_path / "Somewhere_Else" / "Photos", env) == []
    # OneDrive 環境變數不存在時，不檢查 OneDrive 路徑。
    assert (
        photos_dir_warning_reasons(
            tmp_path / "OneDrive" / "Photos",
            {"USERPROFILE": str(tmp_path / "home")},
        )
        == []
    )
