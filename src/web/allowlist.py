"""API 访问来源白名单：基于 TCP 对端的 IP / CIDR 判定，不可通过请求头伪造。"""

import ipaddress

MAX_ENTRIES = 50
MAX_LENGTH = 2000


def is_loopback(ip: str) -> bool:
    """判断是否为回环地址（含 IPv4-mapped IPv6 回环）。"""
    if ip in ('127.0.0.1', '::1', 'localhost'):
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def parse_allowlist(raw: str) -> tuple[list[str], str | None]:
    """解析逗号/换行/分号分隔的 IP / CIDR 列表，返回 (规范化列表, 错误信息)。"""
    text = (raw or '').strip()
    if len(text) > MAX_LENGTH:
        return [], f'白名单长度不能超过 {MAX_LENGTH} 字符'
    items = [p.strip() for p in text.replace('\n', ',').replace(';', ',').split(',') if p.strip()]
    if len(items) > MAX_ENTRIES:
        return [], f'白名单最多允许 {MAX_ENTRIES} 条'
    normalized = []
    for item in items:
        try:
            if '/' in item:
                normalized.append(str(ipaddress.ip_network(item, strict=False)))
            else:
                normalized.append(str(ipaddress.ip_address(item)))
        except ValueError:
            return [], f'无效的 IP 或 CIDR：{item}'
    return normalized, None


def ip_allowed(ip: str, raw_allowlist: str) -> bool:
    """回环始终放行；其余按白名单精确 IP 或 CIDR 网段匹配。"""
    if is_loopback(ip):
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    items, err = parse_allowlist(raw_allowlist)
    if err:
        return False
    for item in items:
        if '/' in item:
            if addr in ipaddress.ip_network(item, strict=False):
                return True
        elif addr == ipaddress.ip_address(item):
            return True
    return False
