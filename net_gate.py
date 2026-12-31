"""检查本地代理可用性，供浏览器和 HTTP 客户端使用。"""
from __future__ import annotations

import os
import socket
import time
import urllib.parse

_PROBE_TIMEOUT = 0.6          # 秒；本机回环，连不上就是真没起
_CACHE_SECONDS = 3.0          # 一次更新里会问很多次，别每次都做 TCP 握手
_cache: dict[str, object] = {"ts": 0.0, "state": None}
_LAST_NOTE = ""


# ------------------------------------------------------------------ 读配置


def _registry_proxy() -> tuple[str, int] | None:
    """系统（WinINET）代理 —— Edge/Chromium 默认就走它，跟环境变量无关。"""
    try:
        import winreg
    except Exception:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
            if not int(enabled):
                return None
            server, _ = winreg.QueryValueEx(k, "ProxyServer")
    except Exception:
        return None
    if not server:
        return None
    # 可能是 "http=127.0.0.1:7890;https=..." 这种串
    for part in str(server).split(";"):
        part = part.split("=", 1)[-1].strip()
        hp = urllib.parse.urlsplit(part if "//" in part else "http://" + part)
        if hp.hostname:
            try:
                return hp.hostname, int(hp.port or 80)
            except ValueError:
                return None
    return None


def _env_proxy() -> tuple[str, int] | None:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        raw = os.environ.get(name)
        if not raw:
            continue
        hp = urllib.parse.urlsplit(raw if "//" in raw else "http://" + raw)
        if hp.hostname:
            try:
                return hp.hostname, int(hp.port or 80)
            except ValueError:
                continue
    return None


def _tcp_alive(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def state() -> dict:
    """{'dead': bool, 'why': str} —— dead=True 表示“有代理配置但连不上”。"""
    now = time.time()
    cached = _cache.get("state")
    if cached is not None and now - float(_cache["ts"]) < _CACHE_SECONDS:
        return cached  # type: ignore[return-value]

    notes = []
    dead = False
    for label, probe in (("env", _env_proxy), ("system", _registry_proxy)):
        addr = probe()
        if not addr:
            continue
        host, port = addr
        if _tcp_alive(host, port):
            notes.append(f"{label} {host}:{port} OK")
        else:
            dead = True
            notes.append(f"{label} {host}:{port} 连不上")
    st = {"dead": dead, "why": "；".join(notes) or "没有代理配置"}
    _cache["ts"] = now
    _cache["state"] = st
    return st


def proxy_dead() -> bool:
    return bool(state()["dead"])


def reset_cache() -> None:
    _cache["ts"] = 0.0
    _cache["state"] = None


def note() -> str:
    """给日志用的一行说明；只在状态变化时返回非空（避免每次请求都刷屏）。"""
    global _LAST_NOTE
    st = state()
    line = ("代理不可用 -> 抖音直连（" if st["dead"] else "代理可用（") + st["why"] + "）"
    if st["dead"] and _LAST_NOTE != line:
        _LAST_NOTE = line
        return line
    return ""


# ------------------------------------------------------------------ 三个出口


def curl_proxies() -> dict:
    """curl_cffi 的 proxies 参数。空串 = 明确不用代理（libcurl 语义）。"""
    return {"all": ""} if proxy_dead() else {}


def requests_proxies() -> dict:
    """requests 的 proxies 参数。"""
    return {"http": "", "https": ""} if proxy_dead() else {}


def playwright_proxy() -> dict | None:
    """Playwright launch 的 proxy 参数；直接写 direct:// 覆盖系统代理。"""
    return {"server": "direct://"} if proxy_dead() else None


if __name__ == "__main__":
    st = state()
    print(("代理不可用 -> 抖音直连（" if st["dead"] else "代理可用（") + st["why"] + "）")
