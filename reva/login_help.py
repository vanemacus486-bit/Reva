"""Optional, user-requested login guidance. No browser or credential access required."""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class LoginIssue:
    reason: str
    bound_account: bool


class LoginAdvisor(Protocol):
    def suggest(self, issue: LoginIssue, *, timeout: float) -> str:
        """Return a key from HINTS. Adapters must enforce their own I/O timeout."""
        ...


HINTS = {
    'network': '先确认能打开抖音官网，网络恢复后再重试。',
    'verify': '请在抖音官方窗口按提示完成安全验证，然后返回这里查看结果。',
    'scan': '请用原账号在手机上扫码并确认，保留官方窗口，等到身份核验完成。',
    'retry': '稍后重试验证。若仍然失败，可直接重新扫码。',
    'offline': '可以先浏览本地库，之后从设置里的账号页重新登录。',
}
REASONS = frozenset({'session_expired', 'security_check', 'network_error', 'identity_error',
                     'qr_expired', 'login_timeout', 'identity_mismatch', 'access_restricted'})


def suggest(advisor: LoginAdvisor | None, status: dict, task_id: str) -> str:
    task = status.get('task', {})
    if (advisor is None or not isinstance(task_id, str) or not task_id or task.get('id') != task_id
            or task.get('kind') != 'login' or task.get('state') != 'failed'):
        raise ValueError('当前没有可提供建议的登录任务')
    code = task.get('code')
    bound = any(a.get('id') == task.get('account') and a.get('verified') is True
                for a in status.get('accounts', []))
    issue = LoginIssue(code if isinstance(code, str) and code in REASONS else 'unknown', bound)
    try:
        key = advisor.suggest(issue, timeout=5.0)
        if type(key) is str and key in HINTS:
            return HINTS[key]
    except Exception:
        pass  # Provider errors can contain private data. Do not log or propagate them.
    return '暂时无法获取建议，仍可手动重试。'
