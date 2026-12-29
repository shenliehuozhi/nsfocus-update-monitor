"""邮件通知器 —— 支持附件下载."""
import socket
import os
import smtplib
import tempfile
import time
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from email.utils import formataddr

import requests

from src.core.logger import get_logger
from src.notifiers import attachment_cache
from src.notifiers.base import BaseNotifier, NotificationMessage, DeliveryResult, _format_html_body, _pkg_type_label, _rollback_prefix

logger = get_logger('email')


ATTACHMENT_MAX_SIZE = int(os.getenv('MONITOR_ATTACHMENT_MAX_SIZE', '10485760'))
# 硬上限：无论客户档案/规则/全局如何配置，单个附件都不允许超过 100MB。
# 大附件下载耗时长、Base64 编码后邮件体积再膨胀约 33%，且多数邮箱拒收；
# 超过硬上限的包一律不附加，正文保留下载地址与 MD5。
ATTACHMENT_HARD_LIMIT_MB = 100
ATTACHMENT_HARD_LIMIT_SIZE = ATTACHMENT_HARD_LIMIT_MB * 1048576


def clamp_attachment_limit_mb(value, default: int = 0) -> int:
    """把配置里的附件上限规整到 0（跟随上级默认）或 1..100MB。"""
    try:
        num = int(float(value or 0))
    except (TypeError, ValueError):
        num = default
    if num <= 0:
        return 0
    return min(num, ATTACHMENT_HARD_LIMIT_MB)


def effective_attachment_limit_bytes(customer_attach_mb: int) -> int:
    """按客户档案上限 / 全局默认计算生效附件上限，并强制 100MB 硬上限。"""
    try:
        mb = int(customer_attach_mb or 0)
    except (TypeError, ValueError):
        mb = 0
    size = mb * 1048576 if mb > 0 else ATTACHMENT_MAX_SIZE
    return min(size, ATTACHMENT_HARD_LIMIT_SIZE)


def build_email_subject(message: NotificationMessage) -> str:
    """构建邮件主题（发送与预览同源）。"""
    if message.product_name:
        return f'{_rollback_prefix(message)}{message.product_name} {_pkg_type_label(message.package_type)} 发布了新版本'
    # 系统通知(推送汇总等)没有产品字段:用消息标题,不要套"发布了新版本"
    return message.title or '绿盟监控 - 系统通知'


def build_email_html(message: NotificationMessage, attached: bool,
                     sender_contact: dict | None = None) -> str:
    """构建邮件 HTML 正文（发送与预览同源）。

    attached=True 时追加「已附带附件」正向提示；无附件时在正文底部显式给出
    可点击的官网下载地址（超限降级时收件人仍能直接下载），两种情况下都保留
    MD5 校验段。
    """
    if message.product_name:
        html_body = _format_html_body(message, message.is_rollback,
                                      sender_contact=sender_contact,
                                      show_download_btn=not attached)
    else:
        # 系统通知:纯文本正文,不渲染产品元数据/MD5 校验段
        import html as _html
        html_body = message.description_html or (
            '<div style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\','
            'sans-serif;font-size:14px;color:#333;line-height:1.6">'
            + _html.escape(message.description_full or '').replace('\n', '<br/>')
            + '</div>'
        )
    if message.product_name and not message.is_rollback:
        md5_guide = f'''
        <div style="margin-top:12px;padding:12px;background:#f0f8ff;border-radius:4px;border-left:4px solid #1e90ff;font-size:13px;color:#333">
            <strong style="color:#1e90ff">🔍 MD5 校验</strong><br/>
            <span style="color:#666">建议下载后校验文件完整性：</span><br/>
            <strong>Linux/macOS：</strong><code style="background:#e8e8e8;padding:2px 6px;border-radius:3px;font-family:monospace">md5sum {message.file_name}</code><br/>
            <strong>Windows：</strong><code style="background:#e8e8e8;padding:2px 6px;border-radius:3px;font-family:monospace">certutil -hashfile {message.file_name} MD5</code><br/>
            预期值：<code style="background:#e8e8e8;padding:2px 6px;border-radius:3px;font-family:monospace">{message.md5_hash}</code>
        </div>
        '''
        # 有附件时的正向提示:附件和官网链接都可以,并提醒校验 MD5。
        attach_note = ''
        if attached and message.download_url:
            attach_note = f'''
            <p style="color:#1d4ed8;font-size:14px;margin:16px 0 8px 0;padding:10px;background:#eef6ff;border-radius:4px;border-left:4px solid #1e90ff">
            📎 本邮件已附带升级包附件（{message.size_display}），也可<a href="{message.download_url}" style="color:#1d4ed8;font-weight:bold">从官网下载</a>。下载后请按下方方法校验 MD5。
            </p>
            '''
        # 无附件（超过上限 / 硬上限 / 下载失败降级）时，在正文底部显式给出下载地址，
        # 避免收件人只看到 MD5 校验段却找不到下载入口。
        download_note = ''
        if (not attached) and message.download_url:
            download_note = f'''
            <p style="color:#1d4ed8;font-size:14px;margin:16px 0 8px 0;padding:10px;background:#eef6ff;border-radius:4px;border-left:4px solid #1e90ff">
            📥 本邮件未附带附件（{message.size_display}），请<a href="{message.download_url}" style="color:#1d4ed8;font-weight:bold">点击官网下载</a>：<br/>
            <a href="{message.download_url}" style="color:#1d4ed8;word-break:break-all">{message.download_url}</a>
            </p>
            '''

        combined = attach_note + download_note + md5_guide
        html_body = html_body.replace('</table>\n</td></tr>', f'</table>\n{combined}\n</td></tr>', 1)
    return html_body


# ── Test log writers ────────────────────────────────────────────────
# Imported from src.notifiers._log so all channels (email + robot) share
# the same writer API (info/warn/error/ok + disk append + in-memory lines).
from src.notifiers._log import (  # noqa: F401  re-exported
    TestLogWriter,
    PushLogWriter,
    _NullLogWriter,
)


class EmailNotifier(BaseNotifier):
    channel_type = 'email'

    @staticmethod
    def _load_sender_contact() -> dict | None:
        try:
            from src.models.database import query
            rows = query(
                "SELECT key, value FROM system_settings "
                "WHERE key IN ('ops_contact_name','ops_contact_email','ops_contact_phone')"
            )
            if not rows:
                return None
            data = {r['key']: (r['value'] or '') for r in rows}
            return {
                'name': data.get('ops_contact_name', ''),
                'email': data.get('ops_contact_email', ''),
                'phone': data.get('ops_contact_phone', ''),
            }
        except Exception as e:
            logger.debug(f'Failed to load sender contact: {e}')
            return None

    def send(self, message: NotificationMessage, config: dict) -> DeliveryResult:
        # ── 1. 提取配置 ──────────────────────────────────────────
        smtp_host = config.get('smtp_host', '')
        smtp_port = int(config.get('smtp_port', 465))
        smtp_user = config.get('smtp_user', '')
        smtp_password = config.get('smtp_password', '')
        from_name = config.get('from_name', '绿盟升级通知')
        to_list = config.get('to_list', [])
        rule_emails = config.get('rule_emails', '')
        if rule_emails:
            extra = [e.strip() for e in rule_emails.split(',') if e.strip()]
            to_list = list(dict.fromkeys(to_list + extra))
        customer_attach_mb = int(config.get('attachment_max_mb', 0))
        logger.info(f'[EMAIL] customer_attach_mb is {customer_attach_mb}')
        max_attach = effective_attachment_limit_bytes(customer_attach_mb)
        if customer_attach_mb > ATTACHMENT_HARD_LIMIT_MB or (customer_attach_mb <= 0 and ATTACHMENT_MAX_SIZE > ATTACHMENT_HARD_LIMIT_SIZE):
            logger.warning(f'[EMAIL] Attachment limit clamped to hard cap {ATTACHMENT_HARD_LIMIT_MB}MB '
                           f'(configured customer={customer_attach_mb}MB, default={ATTACHMENT_MAX_SIZE // 1048576}MB)')

        is_test_mode = bool(config.get('_test_log_writer'))
        log = config.get('_test_log_writer') if is_test_mode else _NullLogWriter()

        # ── 2. 记录接收到的消息摘要 ────────────────────────────
        logger.info(f'[EMAIL] Sending notification: product={message.product_name}, '
                    f'file={message.file_name}, size={message.file_size}B, '
                    f'url={message.download_url[:80] if message.download_url else "None"}...')
        log.info(f'📧 开始发送邮件通知')
        log.info(f'  产品: {message.product_name}')
        log.info(f'  文件: {message.file_name} ({message.size_display})')
        log.info(f'  MD5: {message.md5_hash}')
        log.info(f'  下载链接: {message.download_url}')
        log.info(f'  是否回滚: {message.is_rollback}')

        # ── 3. 收件人检查 ──────────────────────────────────────
        if not to_list:
            if is_test_mode:
                to_list = [smtp_user] if smtp_user else []
            if not to_list:
                log.error('❌ 无收件人 (to_list为空且无rule_emails)')
                logger.warning('[EMAIL] No recipient configured')
                return DeliveryResult(False, 'email', config.get('name', ''),
                                      'No recipient configured', sender=smtp_user)

        log.info(f'  收件人({len(to_list)}): {", ".join(to_list[:5])}{"..." if len(to_list)>5 else ""}')

        if not smtp_host:
            log.error('❌ SMTP_HOST 为空')
            return DeliveryResult(False, 'email', config.get('name', ''),
                                  'Missing SMTP config', sender=smtp_user)

        # ── 4. 速率限制 ──────────────────────────────────────────
        ch_id = int(config.get('_channel_id') or 0)
        cust_id = int(config.get('_customer_id') or 0)
        ch_hourly = int(config.get('_email_hourly_limit') or 0)
        ch_daily = int(config.get('_email_daily_limit') or 0)
        cust_hourly = int(config.get('_cust_hourly_limit') or 10)
        cust_daily = int(config.get('_cust_daily_limit') or 50)
        global_hourly = int(config.get('_global_hourly_limit') or 100)
        global_daily = int(config.get('_global_daily_limit') or 500)

        from src.core.email_rate_limiter import (
            check_channel, check_customer, check_global, record as limiter_record
        )

        if ch_id:
            allowed, reason = check_channel(ch_id, ch_hourly, ch_daily)
            if not allowed:
                log.warn(f'⛔ 渠道限流: {reason}')
                logger.warning(f'[EMAIL] Channel rate limit: {reason}')
                return DeliveryResult(False, 'email', config.get('name', ''), reason, sender=smtp_user)
        if cust_id:
            allowed, reason = check_customer(cust_id, cust_hourly, cust_daily)
            if not allowed:
                log.warn(f'⛔ 客户限流: {reason}')
                logger.warning(f'[EMAIL] Customer rate limit: {reason}')
                return DeliveryResult(False, 'email', config.get('name', ''), reason, sender=smtp_user)
        allowed, reason = check_global(global_hourly, global_daily)
        if not allowed:
            log.warn(f'⛔ 全局限流: {reason}')
            logger.warning(f'[EMAIL] Global rate limit: {reason}')
            return DeliveryResult(False, 'email', config.get('name', ''), reason, sender=smtp_user)

        log.info('✅ 速率限制检查通过')

        # ── 5. 构建邮件主题 ──────────────────────────────────────
        subject = build_email_subject(message)
        log.info(f'  主题: {subject}')

        # ── 6. 附件处理（新增详细日志）─────────────────────────
        sender_contact = self._load_sender_contact()

        # 判断是否可能附加，并记录「为什么没附」——推送历史和手动推送结果
        # 会展示这个状态，用户不用翻日志也能确认这封邮件带没带附件。
        attachment_possible = bool(
            message.file_size > 0
            and message.file_size <= max_attach
            and message.download_url
        )
        if not message.download_url:
            attachment_status = 'skipped_no_url'
        elif message.file_size <= 0:
            attachment_status = 'skipped_empty'
        elif message.file_size > max_attach:
            attachment_status = 'skipped_too_large'
        else:
            attachment_status = ''

        logger.info(f'[EMAIL] Attachment check: file_size={message.file_size}, '
                    f'max_attach={max_attach}, download_url={bool(message.download_url)}, '
                    f'possible={attachment_possible}')

        log.info(f'📎 附件检查: 文件大小={message.size_display}, 上限={customer_attach_mb or "默认"}MB')
        if not message.download_url:
            log.warn('⚠️ 无下载链接，无法添加附件')
        elif message.file_size > max_attach:
            log.warn(f'⚠️ 文件大小({message.size_display})超过上限({max_attach//1048576}MB)，不附加')
        elif message.file_size <= 0:
            log.warn('⚠️ 文件大小为0，跳过附件')

        def compose(with_attachment: bool):
            """构建邮件。with_attachment=False 时与「包大小超限」路径一致：走下载链接。"""
            email_msg = MIMEMultipart('mixed')
            email_msg['Subject'] = subject
            email_msg['From'] = formataddr((from_name, smtp_user))
            email_msg['To'] = ', '.join(to_list)

            attached = False
            status = attachment_status
            if with_attachment and attachment_possible:
                log.info('📥 开始下载附件...')
                attached = self._attach_file(email_msg, message, max_attach, log)
                if attached:
                    status = 'attached'
                    log.ok(f'✅ 附件已成功附加: {message.file_name}')
                    logger.info(f'[EMAIL] Attachment attached: {message.file_name}')
                else:
                    status = 'download_failed'
                    log.warn(f'⚠️ 附件下载失败，将在正文中显示下载链接')
                    logger.warning(f'[EMAIL] Attachment download failed: {message.file_name} [EVT:attachment_download_failed]')
                    try:
                        from src.core.event_reporter import report_log_event
                        report_log_event(
                            'app.log', '采集错误', 'download failed',
                            context=f'[EMAIL] Attachment download failed: {message.file_name}',
                            source='email')
                    except Exception:
                        pass
            elif with_attachment:
                log.info('⏭️ 不满足附件附加条件，跳过')

            # ── 7. 构建HTML正文（含下载提示）─────────────────────
            html_body = build_email_html(message, attached, sender_contact=sender_contact)
            email_msg.attach(MIMEText(html_body, 'html', 'utf-8'))
            return email_msg, attached, status

        email_msg, attachment_attached, attachment_status = compose(True)

        # ── 8. SMTP 发送（已有日志）─────────────────────────────
        log.info(f'📤 开始SMTP发送: {smtp_host}:{smtp_port} (加密: {config.get("smtp_encryption", "ssl")})')
        log.info(f'  发件人: {formataddr((from_name, smtp_user))}')
        log.info(f'  收件人: {", ".join(to_list)}')

        server = None
        try:
            t0 = time.monotonic()
            encryption = (config.get('smtp_encryption') or '').lower()
            if encryption not in ('ssl', 'starttls'):
                log.error(f'❌ 不支持的加密方式: {encryption}')
                return DeliveryResult(False, 'email', config.get('name', ''),
                                      'Encryption required: SSL or STARTTLS', sender=smtp_user)

            if encryption == 'ssl':
                log.info(f'🔒 使用SSL连接 {smtp_host}:{smtp_port}')
                server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15)
            else:
                log.info(f'🔓 使用STARTTLS连接 {smtp_host}:{smtp_port}')
                server = smtplib.SMTP(smtp_host, smtp_port, timeout=15)
                server.ehlo()
                caps = sorted((server.esmtp_features or {}).keys())
                log.info(f'  ESMTP能力: {", ".join(caps)}')
                if not server.has_extn('starttls'):
                    log.error('❌ 服务器不支持STARTTLS')
                    return DeliveryResult(False, 'email', config.get('name', ''),
                                          'Server does not advertise STARTTLS', sender=smtp_user)
                log.info('🔒 升级TLS...')
                server.starttls()
                server.ehlo()

            log.info(f'✅ 连接成功 ({(time.monotonic()-t0)*1000:.0f}ms)')
            log.info(f'🔑 登录用户: {smtp_user}')
            t_login = time.monotonic()
            try:
                server.sock.settimeout(60)  # 30 秒超时，覆盖 smtplib 的 timeout
                log.info(f'Socket timeout set to 30s')
            except Exception as e:
                log.warn(f'Could not set socket timeout: {e}')
            server.login(smtp_user, smtp_password)
            log.info(f'✅ 登录成功 ({(time.monotonic()-t_login)*1000:.0f}ms)')

            def send_once(msg, attached):
                payload_size = len(msg.as_string().encode('utf-8'))
                log.info(f'📨 发送邮件 (大小: {payload_size//1024}KB, 附件: {"有" if attached else "无"})')
                t_send = time.monotonic()
                logger.info('[EMAIL] Before sendmail')
                refused = server.sendmail(smtp_user, to_list, msg.as_string())
                logger.info('[EMAIL] After sendmail, refused=' + str(refused))
                log.info(f'✅ 发送完成 ({(time.monotonic()-t_send)*1000:.0f}ms)')
                return refused

            try:
                refused = send_once(email_msg, attachment_attached)
            except smtplib.SMTPDataError as e:
                # 对端以尺寸类错误拒收带附件的邮件时，去掉附件重发一次（与「包大小超限」同等效果）。
                # 仅在系统日志记录降级，不在正文里提示，避免收件人看到额外的降级说明。
                if not attachment_attached or not self._is_size_reject(e):
                    raise
                log.warn(f'⚠️ 对端拒收带附件邮件({e.smtp_code})，按附件超限处理，改为无附件重发')
                logger.warning(f'[EMAIL] DATA rejected with attachment ({e.smtp_code} {e.smtp_error}); '
                               f'retrying without attachment')
                try:
                    from src.models.attachment_alert import record_reject
                    record_reject(
                        rule_id=int(config.get('_rule_id') or 0),
                        channel_id=ch_id,
                        customer_id=cust_id,
                        attachment_mb=max_attach // 1048576,
                        smtp_code=int(getattr(e, 'smtp_code', 0) or 0),
                        file_name=message.file_name or '',
                    )
                except Exception as alert_exc:
                    logger.debug(f'[EMAIL] record attachment alert failed: {alert_exc}')
                try:
                    server.rset()
                except Exception:
                    pass
                email_msg, attachment_attached, attachment_status = compose(False)
                attachment_status = 'skipped_size_reject'
                refused = send_once(email_msg, False)

            if refused:
                refused_str = '; '.join(f'{rcpt}={code} {msg}' for rcpt, (code, msg) in refused.items())
                log.warn(f'⚠️ 部分收件人拒绝: {refused_str}')
                server.quit()
                return DeliveryResult(False, 'email', config.get('name', ''),
                                      f'Recipients refused: {refused_str}', sender=smtp_user)

            server.quit()
            log.ok(f'✅ 邮件发送成功! 总耗时 {(time.monotonic()-t0)*1000:.0f}ms')

            if ch_id or cust_id:
                limiter_record(ch_id, cust_id)
                log.info(f'📊 已记录限流计数: channel={ch_id}, customer={cust_id}')

            logger.info(f'[EMAIL] Sent successfully to {len(to_list)} recipients: {message.file_name}')
            return DeliveryResult(
                True, 'email', config.get('name', ''), sender=smtp_user,
                attachment_status=attachment_status,
                attachment_size=(message.file_size if attachment_attached else 0),
            )

        except smtplib.SMTPAuthenticationError as e:
            log.error(f'❌ SMTP认证失败: {e.smtp_code} {e.smtp_error}')
            logger.error(f'[EMAIL] SMTP auth failed: {e.smtp_code} {e.smtp_error} [EVT:smtp_auth_failed]')
            try:
                from src.core.event_reporter import report_log_event
                report_log_event(
                    'app.log', '认证错误', 'SMTP auth failed',
                    context=f'[EMAIL] SMTP auth failed: {e.smtp_code} {e.smtp_error}',
                    source='email')
            except Exception:
                pass
            return DeliveryResult(False, 'email', config.get('name', ''), f'{e.smtp_code} {e.smtp_error}', sender=smtp_user)
        except smtplib.SMTPRecipientsRefused as e:
            refused_str = '; '.join(f'{rcpt}={code} {msg}' for rcpt, (code, msg) in e.recipients.items())
            log.error(f'❌ 收件人全部拒绝: {refused_str}')
            logger.error(f'[EMAIL] Recipients refused: {refused_str}')
            return DeliveryResult(False, 'email', config.get('name', ''), f'Recipients refused: {refused_str}', sender=smtp_user)
        except smtplib.SMTPServerDisconnected as e:
            log.error(f'❌ 服务器断开: {e}')
            logger.error(f'[EMAIL] Server disconnected: {e}')
            return DeliveryResult(False, 'email', config.get('name', ''), f'Server disconnected: {e}', sender=smtp_user)
        except smtplib.SMTPException as e:
            log.error(f'❌ SMTP错误: {e}')
            logger.error(f'[EMAIL] SMTP error: {e}')
            return DeliveryResult(False, 'email', config.get('name', ''), str(e), sender=smtp_user)
        except TimeoutError as e:
            log.error(f'❌ 连接超时: {e}')
            logger.error(f'[EMAIL] Timeout: {e}')
            return DeliveryResult(False, 'email', config.get('name', ''), f'Timeout: {e}', sender=smtp_user)
        except OSError as e:
            log.error(f'❌ 网络错误: {e}')
            logger.error(f'[EMAIL] Network error: {e}')
            return DeliveryResult(False, 'email', config.get('name', ''), f'Network: {e}', sender=smtp_user)
        except Exception as e:
            log.error(f'❌ 未知错误: {type(e).__name__}: {e}')
            logger.error(f'[EMAIL] Unexpected error: {type(e).__name__}: {e}')
            return DeliveryResult(False, 'email', config.get('name', ''), f'{type(e).__name__}: {e}', sender=smtp_user)
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    pass

    @staticmethod
    def _is_size_reject(exc) -> bool:
        """DATA 阶段被拒是否可归因于邮件/附件体积超限。

        552 是 RFC 823 的「存储/尺寸超限」；部分对端用 550/554 并在文本里说明
        size / too large / exceed / limit 等，一并识别。
        """
        code = getattr(exc, 'smtp_code', 0) or 0
        if code == 552:
            return True
        text = str(getattr(exc, 'smtp_error', '') or '').lower()
        return any(k in text for k in (
            'size', 'large', 'exceed', 'limit', 'too big', 'capacity', 'quota',
        ))

    def check_credentials(self, config: dict) -> tuple[bool, str]:
        """只做 SMTP 连接 + 登录，不发任何邮件。供每日渠道体检调用。

        返回 (是否可用, 失败原因)。
        """
        smtp_host = config.get('smtp_host', '')
        smtp_port = int(config.get('smtp_port', 465))
        smtp_user = config.get('smtp_user', '')
        smtp_password = config.get('smtp_password', '')
        encryption = (config.get('smtp_encryption') or '').lower()

        if not smtp_host or not smtp_user:
            return False, 'SMTP 配置不完整 (host 或 user 为空)'
        if encryption not in ('ssl', 'starttls'):
            return False, f'不支持的加密方式: {encryption or "未配置"}'

        server = None
        try:
            if encryption == 'ssl':
                server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15)
            else:
                server = smtplib.SMTP(smtp_host, smtp_port, timeout=15)
                server.ehlo()
                if not server.has_extn('starttls'):
                    return False, '服务器不支持 STARTTLS'
                server.starttls()
                server.ehlo()
            server.login(smtp_user, smtp_password)
            return True, ''
        except smtplib.SMTPAuthenticationError as e:
            return False, f'认证失败 {e.smtp_code} {e.smtp_error}'
        except smtplib.SMTPException as e:
            return False, f'SMTP 错误: {e}'
        except (TimeoutError, OSError) as e:
            return False, f'网络错误: {type(e).__name__}: {e}'
        except Exception as e:
            return False, f'未知错误: {type(e).__name__}: {e}'
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    pass

    @staticmethod
    def _attach_bytes(msg: MIMEMultipart, content: bytes, filename: str, log=None) -> None:
        if log is None:
            log = _NullLogWriter()
        log.info('  📎 构建MIME附件...')
        part = MIMEBase('application', 'octet-stream')
        part.set_payload(content)
        encoders.encode_base64(part)
        part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
        msg.attach(part)
        log.ok(f'✅ 附件已挂载: {filename} ({len(content)}B)')
        logger.info(f'[EMAIL] Attachment attached: {filename} ({len(content)}B)')

    def _attach_file(self, msg: MIMEMultipart, message: NotificationMessage, max_size: int, log=None) -> bool:
        """下载并附加文件到邮件。返回 True 表示成功附加。

        开启附件缓存后，同一文件（MD5+文件名+大小）在有效期内只下载一次。
        """
        if log is None:
            log = _NullLogWriter()

        log.info(f'📥 _attach_file: 开始处理 {message.download_url}')
        log.info(f'  文件名: {message.file_name}, 大小限制: {max_size}B')

        if message.file_size <= 0 or message.file_size > max_size:
            log.info('  文件大小不在附件上限内，跳过下载与缓存')
            return False

        cache_key = attachment_cache.message_key(message)
        with attachment_cache.key_lock(cache_key):
            cached = attachment_cache.lookup(message, max_size, log=log)
            if cached:
                content, filename = cached
                try:
                    self._attach_bytes(msg, content, filename, log)
                    return True
                except Exception as e:
                    log.warn(f'⚠️ 附件缓存挂载失败: {type(e).__name__}: {e}')
                    logger.warning(f'[EMAIL] Cached attachment attach failed: {e}')
                    # 缓存内容损坏时丢弃该条目，退回直连下载
                    attachment_cache.invalidate(cache_key)

            log.info('  缓存未命中，开始下载')
            try:
                # ── 发起下载请求 ─────────────────────────────────────
                # 注意：这里没有携带 Cookie，绿盟下载需要 PHPSESSID
                log.info('  GET请求 (不带Cookie)')
                # 大文件下载：连接 15s、读取 120s；超过硬上限的包在下载前已拦截，这里再按响应头与实收体积双重校验
                resp = requests.get(message.download_url, timeout=(15, 120), stream=True)
                log.info(f'  响应状态码: {resp.status_code}')

                # 检查302重定向（缺少Session）
                if resp.status_code == 302:
                    location = resp.headers.get('Location', '')
                    log.warn(f'⚠️ 收到302重定向 -> {location}')
                    log.warn('⚠️ 可能原因: 缺少PHPSESSID Cookie (未登录)')
                    logger.warning(f'[EMAIL] Attachment download 302 redirect: {message.download_url} -> {location}')
                    return False

                if resp.status_code != 200:
                    log.warn(f'⚠️ HTTP状态码异常: {resp.status_code}')
                    logger.warning(f'[EMAIL] Attachment download HTTP {resp.status_code}: {message.download_url}')
                    return False

                # 响应头声明超限则直接放弃，不把大文件读进内存
                try:
                    declared = int((resp.headers or {}).get('Content-Length') or 0)
                except (TypeError, ValueError):
                    declared = 0
                if declared > max_size:
                    log.warn(f'⚠️ 响应声明大小 {declared}B 超过限制 {max_size}B，跳过下载内容')
                    return False

                # ── 读取内容 ─────────────────────────────────────────
                content = resp.content
                content_size = len(content)
                log.info(f'  下载完成: {content_size}B')

                if content_size == 0:
                    log.warn('⚠️ 下载内容为空')
                    return False

                if content_size > max_size:
                    log.warn(f'⚠️ 文件大小 {content_size}B 超过限制 {max_size}B')
                    return False

                # 提取文件名（缓存时一并保存，命中后无需再解析响应头）
                filename = message.file_name
                cd = resp.headers.get('Content-Disposition', '')
                import re
                fn_match = re.search(r'filename="?([^"\s;]+)"?', cd)
                if fn_match:
                    filename = fn_match.group(1)
                    log.info(f'  从Content-Disposition提取文件名: {filename}')
                filename = os.path.basename(str(filename or '').replace('\\', '/')) or 'attachment.bin'

                attachment_cache.store(message, content, filename, max_size, log=log)
                self._attach_bytes(msg, content, filename, log)
                return True

            except requests.Timeout as e:
                log.warn(f'⚠️ 下载超时: {e}')
                logger.warning(f'[EMAIL] Attachment download timeout: {message.download_url}')
                return False
            except requests.ConnectionError as e:
                log.warn(f'⚠️ 连接错误: {e}')
                logger.warning(f'[EMAIL] Attachment connection error: {message.download_url} - {e}')
                return False
            except requests.RequestException as e:
                log.warn(f'⚠️ 请求异常: {e}')
                logger.warning(f'[EMAIL] Attachment request error: {message.download_url} - {e}')
                return False
            except Exception as e:
                log.warn(f'⚠️ 附件处理异常: {type(e).__name__}: {e}')
                logger.warning(f'[EMAIL] Attachment unexpected error: {type(e).__name__}: {e}')
                return False
