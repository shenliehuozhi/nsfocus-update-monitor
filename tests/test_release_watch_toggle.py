"""升级包超期检测（release watch）默认关闭且可配置。

用户反馈默认开启产生的「升级包超期/恢复」事件与日志太多且无用途：
- 默认 release_watch_enabled 未配置 / '0' 时不注册定时任务、不运行检查；
- 关闭后采集数据接口不再返回超期/停更叶子提示；
- 保存关闭时归档未解决的 release_overdue 事件；
- 系统配置页提供「升级包超期检测」开关（保存后生效）。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def test_scheduler_release_watch_disabled_by_default():
    src = _read('src/core/scheduler.py')
    assert "release_watch_enabled = _get_setting('release_watch_enabled', '0') == '1'" in src
    assert "if _get_setting('release_watch_enabled', '0') != '1':" in src
    # 关闭分支必须移除存量任务
    assert "logger.info('[RELEASE-WATCH] job REMOVED (release_watch_enabled=0)')" in src


def test_run_release_watch_skips_when_disabled(monkeypatch):
    import src.core.scheduler as sched
    import src.core.release_watch as rw

    called = []
    monkeypatch.setattr(sched, '_get_setting', lambda key, default='': '0' if key == 'release_watch_enabled' else default)
    monkeypatch.setattr(rw, 'check_release_cadence', lambda *a, **k: called.append(1) or {})

    sched._run_release_watch()

    assert called == []


def test_leaf_hints_suppressed_when_disabled():
    src = _read('src/web/routes/api_routes.py')
    assert "if _scheduler_setting('release_watch_enabled', '0') == '1':" in src
    assert "_leaf_hints = _release_watch.build_leaf_hints(sources, prefer_discovered=False)" in src
    assert "_leaf_hints = {}" in src


def test_save_disabled_resolves_open_overdue_events():
    src = _read('src/web/routes/api_routes.py')
    assert "'scheduler_enabled' in data or 'channel_health_enabled' in data or 'release_watch_enabled' in data" in src
    assert src.count("if data.get('release_watch_enabled') == '0':") >= 2
    assert "resolve_events(event_type='release_overdue', resolved_by='auto')" in src


def test_settings_page_exposes_release_watch_toggle():
    history = _read('src/web/static/js/history.js')
    collection = _read('src/web/static/js/collection.js')
    assert 'id="cfg-release-watch"' in history
    assert '升级包超期检测' in history
    assert "cfg.release_watch_enabled==='1'?'checked':''" in history
    assert "release_watch_enabled:document.getElementById('cfg-release-watch').checked?'1':'0'" in collection
