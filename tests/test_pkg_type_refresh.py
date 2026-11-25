from src.core.scheduler import _pkg_paths_signature


def _paths(rule_url='rule3.0.0'):
    return [
        {'chain': ['产品', '列表', 'V2.0R01F02', '入侵检测规则升级包'],
         'url': f'/update/listBsaUtsDetail/v/{rule_url}'},
        {'chain': ['产品', '列表', 'V2.0R01F02', '引擎升级包'],
         'url': '/update/listBsaUtsDetail/v/engine_V2.0R01F02'},
    ]


def test_same_paths_have_equal_signature():
    assert _pkg_paths_signature(_paths()) == _pkg_paths_signature(_paths())


def test_url_change_detected_when_chain_unchanged():
    old = _paths('rule3.0.0-security-enhance')
    new = _paths('rule3.0.0')
    assert [p['chain'] for p in old] == [p['chain'] for p in new]
    assert _pkg_paths_signature(old) != _pkg_paths_signature(new)


def test_signature_ignores_order_and_extra_keys():
    a = _paths()
    b = [dict(p, path_id='ignored') for p in reversed(a)]
    assert _pkg_paths_signature(a) == _pkg_paths_signature(b)


def test_signature_tolerates_empty():
    assert _pkg_paths_signature(None) == set()
    assert _pkg_paths_signature([]) == set()
