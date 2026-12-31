"""RSAS 漏洞库下载 API — /api/tools/rsas/*

  GET /api/tools/rsas/packages?url=<RSAS 产品路径 URL>[&refresh=1]
      校验 URL 是否属于已启用的 RSAS 产品下的「系统插件升级包 / Web 插件升级包」
      路径（其他产品与路径类型不处理）→ 用采集 Session 实时拉取该路径页面 →
      解析页面表格得到全部历史升级包（不受快照保留窗口限制）→ 返回每条包的版本、
      类型（合集包 / 增量包 / 全量包 / 未标注）、适用基线、大小、发布时间、MD5、
      绝对下载地址，以及按基线依赖生成的升级路线图 roadmap。

下载链接是升级站点公开的附件地址（/update/downloads/id/<id>），由用户复制到
下载工具（IDM / 迅雷 / aria2 等）批量下载，后端不做代理转发，避免服务器重复
消耗下载带宽。每条包同时按所选产品路径补全 package_type、按描述推断早期增量包
类型，并返回清洗后的升级包描述（description / description_short）。
"""

import io
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request, send_file

from src.collectors.nsfocus import (
    NsfocusCollector,
    SessionExpiredError,
    RedirectToLicenseError,
)
from src.core.logger import get_logger
from src.core.rsas_packages import (
    TARGET_PATH_LABELS,
    build_roadmap,
    dedupe_packages,
    is_target_path,
    normalize_package,
    summarize_packages,
)
from src.core.site_url import get_base_url, get_host
from src.diff import parse_rule_packages_from_html
from src.web.auth import require_auth
from src.web.routes.diff_routes import _normalize_vendor_url, _resolve_collect_cookie

logger = get_logger('api.rsas')

bp_rsas = Blueprint('rsas', __name__, url_prefix='/api/tools/rsas')

# RSAS 工具只处理「远程安全评估系统(RSAS)」产品；RSASM / RSAS-AAS 等不在范围内
_ALLOWED_PRODUCTS = ('远程安全评估系统(RSAS)',)

# 页面拉取结果缓存：同一路径短时间内重复点击/刷新筛选不重复请求升级站点
_CACHE_TTL = 180
_CACHE_MAX = 60
_CACHE = {}


def _known_rsas_paths() -> dict:
    """从已启用产品目录收集 RSAS 产品下「系统插件升级包 / Web 插件升级包」路径。

    返回 {path: {'products': [...], 'chains': [[...]], 'types': [...]}}。
    只接受产品名在白名单（远程安全评估系统(RSAS)）且路径叶子为系统插件升级包 /
    Web 插件升级包的路径；RSASM、RSAS-AAS、RSAS 5.0 及系统升级包 / 补丁 / 规则包
    等其他路径一律不进入白名单。路径来源同时兼容 package_type 与
    package_type_discovered，两者任一包含即可通过校验。
    """
    from src.models.database import query

    mapping = {}
    rows = query(
        "SELECT name, package_type, package_type_discovered "
        "FROM content_sources WHERE is_active = 1"
    )
    for r in rows:
        name = r.get('name') or ''
        if name not in _ALLOWED_PRODUCTS:
            continue
        for col in ('package_type', 'package_type_discovered'):
            raw = r.get(col)
            if not raw:
                continue
            try:
                obj = json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, TypeError):
                continue
            if not isinstance(obj, dict):
                continue
            for p in (obj.get('paths') or []):
                if not isinstance(p, dict):
                    continue
                u = (p.get('url') or '').strip().rstrip('/')
                if not u:
                    continue
                chain = [str(x) for x in (p.get('chain') or []) if x]
                if not is_target_path(chain):
                    continue
                entry = mapping.setdefault(u, {'products': [], 'chains': [], 'types': []})
                if name not in entry['products']:
                    entry['products'].append(name)
                if chain and chain not in entry['chains']:
                    entry['chains'].append(chain)
                if chain and chain[-1] not in entry['types']:
                    entry['types'].append(chain[-1])
    return mapping


def _cache_get(full_url: str, refresh: bool):
    if refresh:
        return None
    item = _CACHE.get(full_url)
    if not item:
        return None
    if time.time() - item['ts'] > _CACHE_TTL:
        _CACHE.pop(full_url, None)
        return None
    payload = dict(item['payload'])
    payload['cache'] = 'hit'
    return payload


def _cache_put(full_url: str, payload: dict) -> None:
    if len(_CACHE) >= _CACHE_MAX:
        # 简单淘汰：清掉最旧的一半
        oldest = sorted(_CACHE.items(), key=lambda kv: kv[1]['ts'])[: _CACHE_MAX // 2]
        for k, _ in oldest:
            _CACHE.pop(k, None)
    _CACHE[full_url] = {'ts': time.time(), 'payload': payload}


@bp_rsas.route('/packages', methods=['GET'])
@require_auth
def rsas_packages():
    url = (request.args.get('url') or '').strip()
    refresh = (request.args.get('refresh') or '').strip() in ('1', 'true', 'yes')
    if not url:
        return jsonify({'code': 400, 'message': '缺少 url 参数'}), 400

    full_url = _normalize_vendor_url(url)
    base = get_base_url()
    if not full_url.startswith(base + '/'):
        return jsonify({'code': 400, 'message': f'仅支持 {get_host()} 域名'}), 400

    split = urlsplit(full_url)
    path = (split.path or '').rstrip('/')
    if not path:
        return jsonify({'code': 400, 'message': 'URL 缺少产品路径'}), 400

    try:
        known = _known_rsas_paths()
    except Exception as e:
        logger.error(f'rsas_packages query content_sources failed: {e}')
        return jsonify({'code': 500, 'message': f'无法读取产品配置: {e}'}), 500

    info = known.get(path)
    if not info:
        return jsonify({
            'code': 400,
            'message': (
                f'该路径不在 RSAS 支持范围内：{path}。仅支持 RSAS 产品下的'
                f'「{" / ".join(TARGET_PATH_LABELS)}」路径，请点「选择产品路径」重新选取'
            ),
        }), 400

    cached = _cache_get(full_url, refresh)
    if cached:
        logger.info(f'rsas packages cache HIT path={path}')
        return jsonify({'code': 0, 'data': cached})

    ok, cookie, err = _resolve_collect_cookie()
    if not ok:
        return jsonify({'code': 400, 'message': err}), 400

    collector = NsfocusCollector()
    collector._set_cookie(cookie)
    try:
        resp = collector.session.get(full_url, timeout=30)
        resp.raise_for_status()
        if '/portal/' in resp.url or '/login' in resp.url.lower() or '登录' in resp.text[:200]:
            raise SessionExpiredError('Session invalid (login page redirect)')
        html = resp.text
    except SessionExpiredError as e:
        logger.warning(f'rsas packages session expired: {e} path={path}')
        return jsonify({
            'code': 400,
            'message': '采集 Session（PHPSESSID）已过期或不可用，请在「Session管理」中更新后重试',
        }), 400
    except RedirectToLicenseError as e:
        logger.warning(f'rsas packages redirected to license: {e} path={path}')
        return jsonify({'code': 400, 'message': '升级站点跳转到登录/授权页，请先在「Session管理」更新 Session'}), 400
    except Exception as e:
        logger.error(f'rsas packages fetch failed path={path}: {e}')
        return jsonify({'code': 502, 'message': f'拉取升级包页面失败: {e}'}), 502
    finally:
        try:
            collector.session.close()
        except Exception:
            pass

    try:
        raw_packages = parse_rule_packages_from_html(html, full_url)
    except Exception as e:
        logger.error(f'rsas packages parse failed path={path}: {e}')
        return jsonify({'code': 502, 'message': f'解析升级包页面失败: {e}'}), 502

    path_type = info['types'][0] if info.get('types') else ''
    packages = [normalize_package(p, full_url, path_type) for p in raw_packages]
    packages = dedupe_packages(packages)
    # 最新发布的排在最前；同发布时间按版本号倒序
    packages.sort(
        key=lambda p: (p.get('published_at') or '', p.get('package_version') or ''),
        reverse=True,
    )

    payload = {
        'url': full_url,
        'path': path,
        'products': info['products'],
        'chains': [' › '.join(c) for c in info['chains']],
        'types': info['types'],
        'path_type': path_type,
        'fetched_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'cache': 'miss',
        'summary': summarize_packages(packages),
        'roadmap': build_roadmap(packages),
        'packages': packages,
    }
    _cache_put(full_url, payload)
    logger.info(
        'rsas packages OK path=%s total=%d bundle=%d inc=%d full=%d other=%d',
        path, payload['summary']['total'], payload['summary']['bundle'],
        payload['summary']['incremental'], payload['summary']['full'],
        payload['summary']['other'],
    )
    return jsonify({'code': 0, 'data': payload})


@bp_rsas.route('/guide/export', methods=['POST'])
@require_auth
def rsas_guide_export():
    """把前端已生成的升级指引排版导出为 PDF / DOCX 文件下载。

    仅做文档排版，不重新请求升级站点、不写库；指引数据来自前端当前已选路径与路线。
    """
    body = request.get_json(silent=True) or {}
    fmt = (body.get('fmt') or '').strip().lower()
    guide = body.get('guide') or {}
    if fmt not in ('pdf', 'docx'):
        return jsonify({'code': 400, 'message': '不支持的导出格式，仅支持 pdf / docx'}), 400
    if not isinstance(guide, dict) or (not guide.get('routeRows') and not guide.get('chain')):
        return jsonify({'code': 400, 'message': '指引内容为空，请先获取升级包'}), 400

    from src.core.rsas_guide_export import build_docx, build_pdf

    try:
        data = build_pdf(guide) if fmt == 'pdf' else build_docx(guide)
    except ImportError:
        return jsonify({'code': 500, 'message': 'PDF 导出依赖 reportlab 未安装'}), 500
    except Exception as e:
        logger.error('rsas guide export failed fmt=%s: %s', fmt, e)
        return jsonify({'code': 500, 'message': f'生成 {fmt.upper()} 失败: {e}'}), 500

    slug = re.sub(r'[^A-Za-z0-9_-]', '_', str(guide.get('url') or 'rsas').split('/')[-1]) or 'rsas'
    download_name = f'RSAS升级包下载指引_{slug}.{fmt}'
    mimetype = ('application/pdf' if fmt == 'pdf'
                else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    return send_file(io.BytesIO(data), as_attachment=True,
                     download_name=download_name, mimetype=mimetype)
