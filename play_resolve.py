# -*- coding: utf-8 -*-
"""Bridge 直链解析与本地下载服务（按需启动 + 空闲自退）。

页面（file:// 的 Bridge.html）拿它换抖音直链，好让**自己的 <video>** 播 ——
这样才能「点一下就播」（跨域 iframe 不给自动播）。

  GET /ping                     -> {"ok":true}
  GET /resolve?aweme_id=xxx     -> {"ok":true,"url":...} / {"ok":false,"err":"cookie|net|gone"}
  GET /excluded?tab=<id>        -> {"ok":true,"ids":[...]}   分类页已移出的 id
  POST /exclude  {id,tab,author,desc,undo}  -> {"ok":true,"n":N}   写 douyin_data\\exclude.json
  GET  /cats                    -> {"ok":true,"cats":[{id,label,hint,tags,kw,dance,fit,neg,权重}]}
  POST /cats  {id,label,tags,kw,dance,fit,neg,w_*,min,cap,hint} -> 加/改一条分类规则并重建
                                    写 categories.json（见 reva/classification.py）
  POST /cats/delete  {id}       -> 删一条自定义分类并重建
  POST /cats/rebuild            -> 只按当前 categories.json 重建（不动数据、不联网）
  POST /quit + X-Bridge-Token    -> 停止本地服务（测试用）

「移出」和「分类规则」两路跟 recycle.json 同一个分工：页面是 file://、一个文件都不写，
落盘只能由本地进程做（见 reva/exclusions.py / reva/classification.py）。

启动（隐藏窗口，无黑框）：wscript update-launcher.vbs "tiktokbridge:play"
       直达命令：venv\\Scripts\\pythonw.exe play_resolve.py --serve
它不是常驻进程：IDLE_EXIT 秒没有请求就自己退出，只在你真的在看视频时活着。
日志：douyin_data\\play_resolve.log
"""
import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler
from reva.local_http import BoundedHTTPServer, LocalBoundary
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from reva.paths import PORT, DATA, ACCOUNT, BASE
from reva import downloads
PORT = PORT
IDLE_EXIT = 3600                      # 60 分钟没人用才退出（原 20 分钟：用户「看着看着又要等」多半就是它刚自退、
                                      # 下一条还得重走 wscript→pythonw 拉起 + 轮询 ping，2026-10-14 调长）
LOG = DATA / "play_resolve.log"
_started = time.time()
_last_hit = time.time()


def log(*a):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.unlink()
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class BridgeHTTPServer(BoundedHTTPServer):
    def __init__(self, address, handler, *, token=None, consume_sync=False):
        self.base = BASE
        self.downloads = downloads.Downloads(self.base, ACCOUNT)
        self.cache_lock = threading.Lock()
        self.cache_stop = threading.Event()
        self.cache_thread = None
        super().__init__(address, handler, token=token)
        if consume_sync:
            self.cache_thread = threading.Thread(target=self._consume_sync, daemon=True,
                                                 name='reva-sync-cache')
            self.cache_thread.start()

    def _consume_sync(self):
        # The sync worker publishes to disk. Only the account's playback service
        # owns the download queue, including after a service restart.
        from reva import sync_cache
        while not self.cache_stop.is_set():
            try:
                with self.cache_lock:
                    sync_cache.drain(self.base, self.downloads.account, self.downloads)
            except (OSError, ValueError) as error:
                # Leave undelivered items in the inbox, without logging their contents.
                print('暂存任务读取失败', type(error).__name__, flush=True)
                if self.cache_stop.wait(15):
                    break
            self.cache_stop.wait(2)

    def server_close(self):
        self.cache_stop.set()
        if self.cache_thread is not None:
            self.cache_thread.join(timeout=3)
        super().server_close()

    def cache_setting(self, payload):
        from reva import sync_cache
        account = self.downloads.account
        if payload.get('account') != account:
            raise downloads.DownloadError('下载服务与页面账号不一致')
        with self.cache_lock:
            if payload['action'] == 'cache_set':
                enabled = payload.get('enabled')
                if type(enabled) is not bool:
                    raise downloads.DownloadError('暂存开关无效')
                sync_cache.set_enabled(self.base, account, enabled)
                if not enabled:
                    self.downloads.cancel_pending_sync()
            return {'ok': True, 'account': account,
                    'enabled': sync_cache.is_enabled(self.base, account)}


class Handler(LocalBoundary, BaseHTTPRequestHandler):
    server_version = "BridgePlay/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, obj, code=200):
        if (self.command == 'POST' and self.path.partition('?')[0] == '/downloads'
                and obj.get('ok') is False and 'error' not in obj):
            errors = {401: '下载请求未授权', 403: '下载请求来源无效',
                      408: '下载请求读取超时', 413: '下载请求过大'}
            obj = {'ok': False, 'error': errors.get(code, '下载请求无效')}
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != 'HEAD':
            try:
                self.wfile.write(body)
            except Exception:
                pass

    def do_OPTIONS(self):
        if not self._local_request():
            return
        self.send_response(204)
        if self.path.startswith(downloads.MEDIA_PREFIX):
            origin = self.headers.get('Origin')
            if origin is not None:
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Vary', 'Origin')
                self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Range')
                self.send_header('Access-Control-Allow-Private-Network', 'true')
        else:
            self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        """页面写入口：/log 打点、/exclude 分类「移出」。

        JSON 和历史表单均须带 X-Bridge-Token；在解析 body 前先鉴权。
        """
        global _last_hit
        if not self._local_request() or not self._authorized():
            return
        u = urllib.parse.urlparse(self.path)
        try:
            payload = self._payload(downloads.MAX_BODY) if u.path == '/downloads' else self._payload()
        except OverflowError:
            self.close_connection = True
            return self._send({"ok": False, "err": "body too large"}, 413)
        except (TimeoutError, OSError):
            self.close_connection = True
            return self._send({"ok": False, "err": "body timeout"}, 408)
        except (ValueError, UnicodeError, RecursionError):
            self.close_connection = True
            return self._send({"ok": False, "err": "invalid body"}, 400)
        _last_hit = time.time()
        if u.path == '/downloads':
            try:
                if payload.get('action') in ('cache_get', 'cache_set'):
                    result = self.server.cache_setting(payload)
                else:
                    result = self.server.downloads.dispatch(payload, self.server.server_port)
            except downloads.DownloadError as error:
                return self._send({'ok': False, 'error': str(error)}, 400)
            except Exception:
                return self._send({'ok': False, 'error': '本地下载目录暂不可用，请重试'}, 500)
            return self._send(result)
        if u.path == "/quit":
            self._send({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if u.path == '/recycle/check':
            from reva import recycle_check
            try:
                result, status = recycle_check.dispatch(payload)
            except Exception:
                result, status = {'ok': False, 'error': 'local_read'}, 500
            return self._send(result, status)
        if u.path == '/discover/likes':
            from reva import discover_likes
            try:
                result = discover_likes.dispatch(payload)
            except Exception:
                result = {'state': 'error'}
            return self._send(result)
        if u.path == "/discover":
            # Old library pages must not start a browser or access account data for search.
            if payload.get('action') == 'search':
                return self._send({'state': 'gone'}, 410)
            from reva import discover
            try:
                return self._send(discover.dispatch(payload))
            except ValueError:
                return self._send({"state": "error"}, 400)
        if u.path == "/exclude":
            return self._exclude(payload)
        if u.path == "/cats":
            return self._cats_save(payload)
        if u.path == "/cats/preview":
            return self._cats_preview(payload)
        if u.path == "/cats/delete":
            return self._cats_delete(payload)
        if u.path == "/cats/rebuild":
            return self._cats_rebuild()
        if u.path != "/log":
            return self._send({"ok": False, "err": "404"}, 404)
        try:
            from play_log import plog
            ev = str(payload.pop("ev", "") or "?").strip()
            plog(ev, **payload)
        except Exception:
            pass
        return self._send({"ok": True})

    def _exclude(self, payload):
        """Update the exclusion ledger for the requested category."""
        from reva.classification import ID_RE, RESERVED_CATEGORY_IDS
        tab = str(payload.get("tab") or "").strip()
        if not ID_RE.fullmatch(tab) or tab in RESERVED_CATEGORY_IDS:
            return self._send({"ok": False, "err": "tab"}, 400)
        ids = payload.get("ids")
        if not ids:
            ids = [payload.get("id")]
        if not isinstance(ids, list) or len(ids) > 512:
            return self._send({"ok": False, "err": "ids"}, 400)
        from reva.security import aweme_id
        try:
            ids = [aweme_id(x) for x in ids]
        except ValueError:
            return self._send({"ok": False, "err": "id"}, 400)
        if not ids:
            return self._send({"ok": False, "err": "id"}, 400)
        undo = str(payload.get("undo") or "").lower() in ("1", "true", "yes")
        try:
            import reva.exclusions as bx
            from reva.paths import local_call
            author = str(payload.get('author') or '')
            desc = str(payload.get('desc') or '')
            n = None
            if bx.EXCLUDE == DATA / 'exclude.json':
                n = local_call('exclude', dict(ids=ids, tab=tab, author=author, desc=desc, undo=undo),
                               base=DATA.parent)
            if n is None:
                for aid in ids:
                    n = bx.remove(aid, tab) if undo else bx.add(aid, author, desc, tab)
            log("移出", "撤销" if undo else "+{}".format(len(ids)),
                ids[0] if len(ids) == 1 else "(共{}条)".format(len(ids)), "账本", n)
            return self._send({"ok": True, "n": n, "count": len(ids)})
        except Exception as e:
            log("移出失败", str(ids)[:60], str(e)[:140])
            return self._send({"ok": False, "err": str(e)[:140]}, 500)

    def _cats_save(self, payload):
        """分类规则：加 / 改一条（页面「分类」行右侧的「规则」「＋ 标签」）。

        body 见 reva.classification.save：只传出现的字段，没传的沿用当前规则 —— 页面
        只改 min 也不会把四张词表冲空。写盘后顺手起一次重建（--no-covers，几秒），
        页面靠 stamp.png 自己刷新，这里不等它跑完。
        """
        try:
            import reva.classification as bc
            entry = bc.save(payload or {})
            rebuilt = bc.rebuild()
            log("分类规则保存", entry["id"], entry.get("label"), "重建" if rebuilt else "已安排后续重建")
            return self._send({"ok": True, "cat": entry, "rebuilt": rebuilt, "cats": bc.state()})
        except Exception as e:
            log("分类规则保存失败", str(payload.get("id"))[:40], str(e)[:140])
            return self._send({"ok": False, "err": str(e)[:160]}, 400)

    def _cats_preview(self, payload):
        if payload.get("account") != ACCOUNT:
            return self._send({"ok": False, "err": "此服务与页面的账号不一致"}, 409)
        try:
            import reva.classification as bc
            result = bc.preview(payload)
            return self._send({"ok": True, "account": ACCOUNT, **result})
        except ValueError as e:
            return self._send({"ok": False, "err": str(e)[:160]}, 400)
        except Exception:
            return self._send({"ok": False, "err": "本地库读取失败"}, 500)

    def _cats_delete(self, payload):
        """删除自定义分类并重建。"""
        try:
            import reva.classification as bc
            out = bc.delete(payload.get("id"))
            rebuilt = bc.rebuild()
            log("分类删除", out["id"], "已移除" if out["removed"] else "文件里本来就没有",
                "重建" if rebuilt else "重建已在跑")
            out.update({"rebuilt": rebuilt})
            return self._send(out)
        except Exception as e:
            log("分类删除失败", str(payload.get("id"))[:40], str(e)[:140])
            return self._send({"ok": False, "err": str(e)[:160]}, 400)

    def _cats_rebuild(self):
        """只按当前 categories.json 重建（补封面跳过：规则改动不影响封面）。"""
        try:
            import reva.classification as bc
            rebuilt = bc.rebuild()
            log("分类规则重建", "已起" if rebuilt else "已安排后续重建")
            return self._send({"ok": True, "rebuilt": rebuilt, "cats": bc.state()})
        except Exception as e:
            log("分类规则重建失败", str(e)[:140])
            return self._send({"ok": False, "err": str(e)[:160]}, 500)

    def do_HEAD(self):
        if not self._local_request():
            return
        if self.path.startswith(downloads.MEDIA_PREFIX):
            return self.server.downloads.serve(self, self.path, head=True)
        return self._send({'ok': False, 'err': '404'}, 404)

    def do_GET(self):
        global _last_hit
        if not self._local_request():
            return
        # Native media elements cannot set the API header. Only opaque, per-process
        # URLs issued by the authenticated list can read completed local assets.
        if self.path.startswith(downloads.MEDIA_PREFIX):
            _last_hit = time.time()
            return self.server.downloads.serve(self, self.path)
        u = urllib.parse.urlparse(self.path)
        try:
            q = urllib.parse.parse_qs(u.query, max_num_fields=128,
                                      keep_blank_values=u.path == "/author-profile")
        except ValueError:
            return self._send({"ok": False, "err": "query"}, 400)
        if u.path == "/ping":
            from reva.paths import HOME
            from reva import ledger
            return self._send({"ok": True, "account": ACCOUNT, "home": str(HOME), "port": self.server.server_port, "pid": os.getpid(),
                               "up": round(time.time() - _started, 1), "features": [ledger.FEATURE]})
        if not self._authorized():
            return
        _last_hit = time.time()
        if u.path == "/quit":
            return self._send({"ok": False, "err": "use POST"}, 405)
        if u.path == "/author-profile":
            from reva import author_profile
            try:
                if any(key not in ("id", "uid", "sec_uid", "cursor", "fresh") or len(values) != 1
                       for key, values in q.items()):
                    raise ValueError("invalid query")
                return self._send(author_profile.page(
                    q.get("id", [""])[0], q.get("uid", [""])[0],
                    q.get("sec_uid", [""])[0], q.get("cursor", ["0"])[0],
                    fresh=q.get("fresh") == ["1"]))
            except ValueError:
                return self._send({"ok": False, "err": "input"}, 400)
            except author_profile.ProfileError as error:
                return self._send({"ok": False, "err": str(error)})
            except Exception:
                return self._send({"ok": False, "err": "net"})
        if u.path in ("/comments", "/comments/replies"):
            from reva import comments
            try:
                if any(len(v) != 1 for v in q.values()):
                    raise ValueError("duplicate parameter")
                parent = (q.get("comment_id") or [""])[0]
                if u.path == "/comments/replies" and not parent:
                    raise ValueError("comment_id required")
                if u.path == "/comments" and parent:
                    raise ValueError("use replies route")
                return self._send(comments.page(
                    (q.get("aweme_id") or [""])[0],
                    (q.get("cursor") or ["0"])[0],
                    (q.get("count") or ["20"])[0], parent,
                    **({"discover": True} if q.get("source") == ["discover"] else {})))
            except ValueError:
                return self._send({"ok": False, "err": "input", "msg": "评论请求参数无效"}, 400)
            except comments.CommentsError as error:
                return self._send({"ok": False, "err": error.kind, "msg": str(error)})
            except Exception:
                # Do not expose signed URLs, cookies or upstream response bodies.
                return self._send({"ok": False, "err": "net", "msg": "评论暂时无法加载，请重试"})
        if u.path == "/resolve":
            aid = (q.get("aweme_id") or [""])[0].strip()
            from reva.security import aweme_id
            try:
                aid = aweme_id(aid)
                gear = int((q.get("gear") or ["1080"])[0])
                if gear not in (144, 180, 240, 270, 360, 480, 540, 576, 720, 1080, 1440, 2160):
                    raise ValueError("gear")
            except ValueError:
                return self._send({"ok": False, "err": "id"}, 400)
            t0 = time.time()
            # fresh=1：先作废旧缓存再重取；失败也不回退旧签名。正常缓存上限 25min，
            # playback 会按媒体签名的最早到期时间进一步缩短（留 30 秒余量）。直链签名会过期，
            # 页面在 media4（取不到源）后拿 fresh 重取，能换到一条**新签名**的链 —— 这是「刷很久
            # 后视频放不出来、刷新才好」的自愈关键。不带 fresh 时沿用缓存（省得每点一条都打接口）。
            fresh = str((q.get("fresh") or [""])[0]).lower() in ("1", "true", "yes")
            try:
                from reva import playback
                if q.get('source') == ['discover']:
                    out = playback.resolve(aid, gear, use_cache=not fresh, discover=True)
                else:
                    out = playback.resolve(aid, gear, use_cache=not fresh)
                ms = int((time.time() - t0) * 1000)
                log("resolve", aid, out.get("gear"), out.get("h"), "{:.2f}s".format(time.time() - t0))
                # 结构化打点：页面后续会补上 ready / first_play / stall 事件，按 id+ts 关联
                try:
                    from play_log import plog
                    plog("open", id=str(aid), gear=str(out.get("gear") or ""), h=out.get("h") or 0,
                         kind=str(out.get("kind") or ""), n=out.get("n") or 0,
                         resolve_ms=ms, h265=bool(out.get("h265")), src="resolve")
                except Exception:
                    pass
                return self._send(out)
            except Exception as e:
                kind = getattr(e, "kind", "err")
                # 抖音明确说「这条没了」→ 记进回收站（页面一个文件都不写，持久化只能在这边做）。
                # 零额外请求：这正是解析服务本来就在做的那次查询。cookie/net 类错误不记 ——
                # 那是我们这边的毛病，不代表视频没了（记进去会误伤好视频）。
                if kind == "gone" and (q.get("source") or [""])[0] != "discover":
                    try:
                        import reva.playback as _bp
                        if _bp.record_gone(aid, getattr(e, "reason", ""), str(e), "play"):
                            log("回收站 +1", aid, getattr(e, "reason", "") or "-")
                    except Exception:
                        pass
                log("resolve FAIL", aid, kind, str(e)[:140])
                try:
                    from play_log import plog
                    plog("fail", id=str(aid), err=kind, src="resolve",
                         stall_ms=int((time.time() - t0) * 1000))
                except Exception:
                    pass
                return self._send({"ok": False, "err": kind, "msg": str(e)[:180]})
        if u.path == "/excluded":
            # 分类页「移出」的账本（页面开的时候先问一次；设置里那份「已移出」列表也读它）
            try:
                import reva.exclusions as bx
                from reva.classification import ID_RE, RESERVED_CATEGORY_IDS
                tb = (q.get("tab") or [""])[0]
                if not ID_RE.fullmatch(tb) or tb in RESERVED_CATEGORY_IDS:
                    return self._send({"ok": False, "err": "tab"}, 400)
                return self._send({"ok": True, "tab": tb,
                                   "ids": sorted(bx.ids(tb)), "items": bx.items(tb)})
            except Exception as e:
                return self._send({"ok": False, "err": str(e)[:140]}, 500)
        if u.path == "/cats":
            # 页面「分类」行右侧的「规则」面板：读当前分类规则（账号的 categories.json）
            try:
                import reva.classification as bc
                return self._send({"ok": True, "cats": bc.state()})
            except Exception as e:
                return self._send({"ok": False, "err": str(e)[:160]}, 500)
        if u.path == "/log":
            # 页面端打点（播放质量）。支持 GET 查询串，也支持 POST JSON —— 见 do_POST。
            try:
                from play_log import plog
                ev = (q.get("ev") or [""])[0].strip() or "?"
                plog(ev, **{k: (v[0] if v else "") for k, v in q.items() if k != "ev"})
            except Exception:
                pass
            return self._send({"ok": True})
        return self._send({"ok": False, "err": "404"}, 404)


def _idle_watch(server):
    while True:
        time.sleep(30)
        if time.time() - _last_hit > IDLE_EXIT and not server.downloads.busy:
            log("空闲 {}s，自退".format(IDLE_EXIT))
            os._exit(0)


def _instance_alive():
    """127.0.0.1:PORT 上已经有一个**活着**的实例吗？

    2026-10-14 实测踩到：Windows 上 SO_REUSEADDR（Python HTTPServer 默认开着
    allow_reuse_address）允许**第二个进程也 bind 同一个端口**，两个实例叠在一起，
    请求被谁收不确定 —— 表现就是偶发「空回复 / Failed to fetch」，页面于是显示
    「解析服务没接上」并退回官方 iframe（用户报的「看着看着就加载很久」）。
    这里先探一次：有人应门就直接退出，别去叠。
    """
    import socket
    s = socket.socket()
    s.settimeout(0.6)
    try:
        s.connect(("127.0.0.1", PORT))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def main():
    if _instance_alive():
        log("127.0.0.1:{} 上已有实例在跑，本进程直接退出（不叠第二个）".format(PORT))
        return 0
    from reva.private import prepare_local
    token = prepare_local()
    try:
        srv = BridgeHTTPServer(("127.0.0.1", PORT), Handler, token=token, consume_sync=True)
    except OSError as e:
        log("端口 {} 起不来（{}）：多半已经有一个实例在跑，直接退出".format(PORT, e))
        return 0
    srv.daemon_threads = True
    threading.Thread(target=_idle_watch, args=(srv,), daemon=True).start()
    log("服务启动 http://127.0.0.1:{}（pid {}，空闲 {}s 自退）".format(PORT, os.getpid(), IDLE_EXIT))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
