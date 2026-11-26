from __future__ import annotations

import os
import time
from pathlib import Path

from app.config import EXAMPLE_CONFIG, load_settings
from app.watcher import wechat_detect
from app.watcher.service import WatchService
from app.watcher.wechat_detect import WechatDetection, detect


def _settings(tmp_path: Path):
    loaded = load_settings(EXAMPLE_CONFIG)
    loaded.storage.data_dir = tmp_path / "data"
    loaded.wechat.enabled = False
    loaded.wechat.auto_detect = False
    loaded.wechat.watch_dirs = []
    loaded.wechat.inbox_dir = tmp_path / "inbox"
    return loaded


def test_detects_custom_xwechat_save_location(tmp_path, monkeypatch):
    save_root = tmp_path / "custom-drive"
    data_root = save_root / "xwechat_files"
    (data_root / "wxid_test" / "msg" / "file").mkdir(parents=True)

    config_dir = tmp_path / "appdata" / "Tencent" / "xwechat" / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "save.ini").write_text(str(save_root), encoding="utf-8")

    monkeypatch.setattr(wechat_detect, "_xwechat_config_dir", lambda: config_dir)
    monkeypatch.setattr(wechat_detect, "default_roots", lambda: [])
    monkeypatch.setattr(wechat_detect, "_roots_from_drive_scan", lambda: [])

    settings = _settings(tmp_path)
    settings.wechat.auto_detect = True

    result = detect(settings)

    assert data_root in result.roots
    assert result.available


def test_xwechat_config_supports_key_value_and_utf16(tmp_path, monkeypatch):
    save_root = tmp_path / "drive" / "wechat"
    data_root = save_root / "xwechat_files"
    (data_root / "wxid_test" / "msg" / "file").mkdir(parents=True)

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "save.ini").write_text(
        f"save_path={save_root}", encoding="utf-16"
    )

    monkeypatch.setattr(wechat_detect, "_xwechat_config_dir", lambda: config_dir)

    assert data_root in wechat_detect._roots_from_xwechat_config()


def test_roots_under_finds_nested_onedrive_layout(tmp_path):
    onedrive = tmp_path / "OneDrive"
    data_root = onedrive / "文档" / "xwechat_files"
    data_root.mkdir(parents=True)

    assert wechat_detect._roots_under(onedrive) == [data_root]


def test_known_documents_does_not_crash():
    resolved = wechat_detect._known_documents()
    assert resolved is None or resolved.is_dir()


def test_content_dirs_prefer_file_subdirectory(tmp_path):
    account = tmp_path / "xwechat_files" / "wxid_test"
    file_dir = account / "msg" / "file"
    file_dir.mkdir(parents=True)
    (account / "msg" / "attach" / "chat" / "2026-11" / "Img").mkdir(parents=True)

    settings = _settings(tmp_path)
    service = WatchService(settings, ingest=None)  # type: ignore[arg-type]
    detection = WechatDetection(roots=[tmp_path / "xwechat_files"])

    file_targets, image_targets = service._content_dirs(detection)

    assert file_targets == [file_dir]
    assert image_targets == [account / "msg" / "attach"]


def test_content_dirs_support_wechat_3x_image_layout(tmp_path):
    account = tmp_path / "WeChat Files" / "wxid_test"
    file_dir = account / "FileStorage" / "File"
    file_dir.mkdir(parents=True)
    image_dir = account / "FileStorage" / "MsgAttach"
    image_dir.mkdir(parents=True)

    settings = _settings(tmp_path)
    service = WatchService(settings, ingest=None)  # type: ignore[arg-type]
    detection = WechatDetection(roots=[tmp_path / "WeChat Files"])

    file_targets, image_targets = service._content_dirs(detection)
    service._image_targets = image_targets

    assert file_targets == [file_dir]
    assert image_targets == [image_dir]
    dat = image_dir / "hash" / "Image" / "2026-11" / "abc.dat"
    assert service._is_image_dat(dat)
    assert not service._is_image_dat(image_dir / "hash" / "Thumb" / "2026-11" / "abc.dat")


def test_live_events_ignore_stale_wechat_files(tmp_path):
    file_dir = tmp_path / "account" / "msg" / "file" / "2026-11"
    file_dir.mkdir(parents=True)
    fresh = file_dir / "fresh.pdf"
    fresh.write_bytes(b"%PDF-1.4")
    stale = file_dir / "stale.pdf"
    stale.write_bytes(b"%PDF-1.4")
    now = time.time()
    os.utime(fresh, (now, now))
    os.utime(stale, (now - 30 * 86400, now - 30 * 86400))

    settings = _settings(tmp_path)
    service = WatchService(settings, ingest=None)  # type: ignore[arg-type]
    service._file_targets = [file_dir]

    assert service._should_process(fresh)
    assert not service._should_process(stale)
    # 启动回填按自己的 scan_days 规则决定，不受实时事件的时间窗限制。
    assert service._should_process(stale, assume_stable=True)


def test_backfill_limits_by_age_and_count(tmp_path, monkeypatch):
    file_dir = tmp_path / "account" / "msg" / "file" / "2026-11"
    file_dir.mkdir(parents=True)
    now = time.time()

    newest = file_dir / "newest.pdf"
    newest.write_bytes(b"%PDF-1.4")
    second = file_dir / "second.docx"
    second.write_bytes(b"PK\x03\x04")
    old = file_dir / "old.pdf"
    old.write_bytes(b"%PDF-1.4")
    not_allowed = file_dir / "archive.zip"
    not_allowed.write_bytes(b"PK\x03\x04")

    os.utime(newest, (now, now))
    os.utime(second, (now - 60, now - 60))
    os.utime(old, (now - 30 * 86400, now - 30 * 86400))
    os.utime(not_allowed, (now, now))

    settings = _settings(tmp_path)
    settings.wechat.scan_existing = True
    settings.wechat.scan_days = 7
    settings.wechat.scan_limit = 1

    service = WatchService(settings, ingest=None)  # type: ignore[arg-type]
    service._file_targets = [file_dir]
    submitted: list[Path] = []
    monkeypatch.setattr(
        service, "submit", lambda path, assume_stable=False: submitted.append(path)
    )

    service._backfill()

    assert submitted == [newest]
