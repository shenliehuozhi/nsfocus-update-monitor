"""调度器首次运行时间必须使用调度器（本机）时区。

回归背景：APScheduler 的 BackgroundScheduler 默认以本机时区（如 Asia/Shanghai）
解释无时区的 next_run_time。此前 refresh_scheduler_jobs() 里 4 处首次运行时间和
_next_cleanup_run() 用了 datetime.utcnow()，naive 的 UTC 时间被当成本机时间，
比实际早 8 小时，每次重启都会在 service_error.log 刷出
`Run time of job "..." was missed by ...` 警告。
"""
from datetime import datetime, timedelta

import pytest


class _RecordingScheduler:
    """只记录 add_job 入参的假调度器，避免测试里真的起线程或执行任务。"""

    def __init__(self):
        self.jobs = {}

    def get_job(self, job_id):
        return self.jobs.get(job_id)

    def add_job(self, func, trigger, **kwargs):
        job_id = kwargs.get('id') or getattr(func, '__name__', repr(func))
        self.jobs[job_id] = kwargs

    def reschedule_job(self, job_id, **kwargs):
        pass

    def remove_job(self, job_id):
        self.jobs.pop(job_id, None)


def _settings():
    return {
        'scheduler_enabled': '1',
        'collect_interval': '4',
        'heartbeat_enabled': '1',
        'heartbeat_interval': '30',
        'channel_health_enabled': '1',
        'release_watch_enabled': '1',
        'site_check_interval': '5',
    }


def test_next_cleanup_run_is_next_local_3am():
    import src.core.scheduler as sched

    before = datetime.now()
    nxt = sched._next_cleanup_run()
    after = datetime.now()

    assert nxt.tzinfo is None
    assert (nxt.hour, nxt.minute, nxt.second, nxt.microsecond) == (3, 0, 0, 0)
    assert before < nxt <= after + timedelta(days=1)


def test_refresh_scheduler_jobs_use_local_wall_clock(monkeypatch):
    import src.core.scheduler as sched

    settings = _settings()
    monkeypatch.setattr(sched, '_get_setting', lambda key, default='': settings.get(key, default))
    fake = _RecordingScheduler()
    monkeypatch.setattr(sched, '_scheduler', fake)

    before = datetime.now()
    sched.refresh_scheduler_jobs()
    after = datetime.now()

    assert fake.jobs

    # 这些任务显式指定了首次运行时间，必须落在本地当前时间附近（而不是早 8 小时的 UTC）
    for job_id in ('nsfocus_collect', 'nsfocus_heartbeat', 'nsfocus_digest',
                   'nsfocus_delivery_queue', 'nsfocus_site_check',
                   'nsfocus_db_health', 'nsfocus_db_backup',
                   'nsfocus_cve_extract', 'nsfocus_cve_meta', 'nsfocus_cnvd_import',
                   'nsfocus_release_watch'):
        nrt = fake.jobs[job_id].get('next_run_time')
        assert nrt is not None, job_id
        assert nrt.tzinfo is None, job_id
        assert before - timedelta(seconds=1) <= nrt <= after + timedelta(minutes=10), (job_id, nrt)

    # 数据库清理：下一个本地凌晨 3:00
    cleanup = fake.jobs['nsfocus_db_cleanup'].get('next_run_time')
    assert cleanup is not None
    assert cleanup.tzinfo is None
    assert (cleanup.hour, cleanup.minute, cleanup.second) == (3, 0, 0)
    assert before < cleanup <= after + timedelta(days=1)

    # 纯 cron 任务不传 next_run_time，由 APScheduler 按调度器时区自行计算
    for job_id in ('nsfocus_channel_health', 'nsfocus_cve_extract_full'):
        assert 'next_run_time' not in fake.jobs[job_id], job_id


def test_release_watch_job_is_removed_when_disabled_or_unset(monkeypatch):
    """升级包超期检测默认关闭：未配置或为 0 时不注册任务，并移除存量任务。"""
    import src.core.scheduler as sched

    for settings in ({}, {'release_watch_enabled': '0'}):
        base = _settings()
        base.pop('release_watch_enabled', None)
        base.update(settings)
        monkeypatch.setattr(sched, '_get_setting', lambda key, default='', _s=base: _s.get(key, default))
        fake = _RecordingScheduler()
        # 模拟关闭前已存在的任务
        fake.jobs['nsfocus_release_watch'] = {'id': 'nsfocus_release_watch'}
        monkeypatch.setattr(sched, '_scheduler', fake)

        sched.refresh_scheduler_jobs()

        assert 'nsfocus_release_watch' not in fake.jobs, settings


def test_scheduler_default_timezone_matches_local_clock():
    """APScheduler 调度器时区应与本机时区一致，否则 naive 的 next_run_time 仍会错位。"""
    apscheduler = pytest.importorskip('apscheduler')
    from apscheduler.schedulers.background import BackgroundScheduler

    tz = BackgroundScheduler().timezone
    local_now = datetime.now().astimezone()
    assert local_now.utcoffset() == tz.utcoffset(datetime.now()), apscheduler.__version__
