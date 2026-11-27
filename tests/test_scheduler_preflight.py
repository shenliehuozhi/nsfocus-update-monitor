"""采集前预检：网络错误按 30/90/270s 重试，过期/污染不重试。"""
from pathlib import Path

import src.core.scheduler as sched


def _patch(monkeypatch, results):
    calls = []
    queue = iter(results)

    def fake_check(url):
        calls.append(url)
        return next(queue)

    sleeps = []
    monkeypatch.setattr(sched._collector, 'check_session_status', fake_check)
    monkeypatch.setattr(sched.time, 'sleep', lambda s: sleeps.append(s))
    return calls, sleeps


def test_preflight_retries_network_error_then_succeeds(monkeypatch):
    calls, sleeps = _patch(monkeypatch, [
        ('error', 'timed out'), ('error', 'timed out'), ('ok', ''),
    ])
    status, reason, ms, attempts = sched._preflight_with_retry('/health')
    assert status == 'ok'
    assert attempts == 3
    assert sleeps == [30, 90]
    assert len(calls) == 3


def test_preflight_stops_after_three_retries(monkeypatch):
    calls, sleeps = _patch(monkeypatch, [('error', 'HTTP 502')] * 4)
    status, reason, ms, attempts = sched._preflight_with_retry('/health')
    assert status == 'error'
    assert reason == 'HTTP 502'
    assert attempts == 4
    assert sleeps == [30, 90, 270]
    assert len(calls) == 4


def test_preflight_does_not_retry_expired(monkeypatch):
    calls, sleeps = _patch(monkeypatch, [('expired', 'redirect → /portal/index')])
    status, reason, ms, attempts = sched._preflight_with_retry('/health')
    assert status == 'expired'
    assert attempts == 1
    assert sleeps == []
    assert len(calls) == 1


def test_preflight_does_not_retry_pollution(monkeypatch):
    calls, sleeps = _patch(monkeypatch, [('污染', 'downloadsVm/id')])
    status, reason, ms, attempts = sched._preflight_with_retry('/health')
    assert status == '污染'
    assert attempts == 1
    assert sleeps == []


def test_error_branch_does_not_mark_session_expired():
    src = Path(sched.__file__).read_text(encoding='utf-8')
    assert 'pre-flight failed ({preflight_ok}) — marking expired' not in src
    assert "pre-flight 网络错误" in src
    assert "reason=f'预检失效（{preflight_reason}）'" in src