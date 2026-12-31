"""Read-only comment pages, using the selected playback account's signer/cookie.

No comment/profile/library persistence. Never forward upstream errors or auth data.
"""
import ipaddress
import re
import threading
import unicodedata
from itertools import islice
from urllib.parse import urlsplit

from reva.security import aweme_id


# Leave the shared HTTP worker pool available for playback resolution.
_SLOTS = threading.BoundedSemaphore(4)

# Observed upstream media hosts (2026-12-19 read-only sample):
#   p*-sign.douyinpic.com, p*-ex-*-sign.douyinpic.com, p*-im-emoticon-sign.byteimg.com
# Only these HTTPS CDN suffixes are allowed for media displayed by the page.
_TRUSTED_MEDIA_SUFFIXES = ("douyinpic.com", "byteimg.com")
_ANIMATED_EXTENSIONS = (".gif", ".webp", ".apng")
_VIDEO_EXTENSIONS = (".mp4", ".m3u8", ".mov", ".webm", ".flv", ".mkv")
_UNSUPPORTED_IMAGE_EXTENSIONS = (".heic", ".heif")
_MAX_TEXT = 4000
_MAX_URL = 4096
_MAX_SEGMENTS = 64
_MAX_MEDIA = 9
_MAX_EMOJI = 20
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_EMOJI_TOKEN = re.compile(r"\[[^\[\]\r\n]{1,32}\]")


class CommentsError(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def _number(value, maximum=2**63 - 1):
    raw = str(value)
    if not re.fullmatch(r"[0-9]{1,19}", raw) or int(raw) > maximum:
        raise ValueError("invalid comment pagination")
    return int(raw)


def _text(value, limit=_MAX_TEXT):
    if not isinstance(value, str):
        return ""
    value = _SURROGATE.sub("\ufffd", value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(ch if ch in ("\n", "\t") or (ord(ch) >= 0x20 and ord(ch) != 0x7f) else " "
                    for ch in value)
    value = unicodedata.normalize("NFC", value)
    return value[:limit]


def _count(value):
    try:
        return _number(value)
    except ValueError:
        return 0


def _dimension(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}", value):
        number = int(value)
    else:
        return 0
    return number if 0 <= number <= 10000 else 0


def _media_url(value):
    """Allow only credential-free HTTPS URLs on the observed trusted CDN hosts."""
    if not isinstance(value, str) or not value or len(value) > _MAX_URL:
        return ""
    if value != value.strip() or "\\" in value:
        return ""
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7f for ch in value):
        return ""
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = (parsed.hostname or "").lower()
    except ValueError:
        return ""
    if parsed.scheme.lower() != "https" or parsed.username is not None or parsed.password is not None:
        return ""
    if port not in (None, 443) or parsed.fragment:
        return ""
    if not host or len(host) > 253 or host.startswith(".") or host.endswith(".") or ".." in host:
        return ""
    if not re.fullmatch(r"[a-z0-9.-]+", host):
        return ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return ""
    if not any(host == suffix or host.endswith("." + suffix) for suffix in _TRUSTED_MEDIA_SUFFIXES):
        return ""
    return value


def _renderable_image(url):
    """Reject known non-displayable formats; unknown CDN suffixes (.image) degrade to <img>."""
    url = _media_url(url)
    if not url:
        return ""
    path = urlsplit(url).path.lower()
    if path.endswith(_VIDEO_EXTENSIONS) or path.endswith(_UNSUPPORTED_IMAGE_EXTENSIONS):
        return ""
    return url


def _image_urls(container):
    if isinstance(container, str):
        container = {"url": container}
    if not isinstance(container, dict):
        return
    urls = container.get("url_list")
    candidates = urls[:8] if isinstance(urls, list) else []
    seen = set()
    for candidate in [*candidates, container.get("url")]:
        url = _renderable_image(candidate)
        if url and url not in seen:
            seen.add(url)
            yield url


def _url_from(container):
    return next(_image_urls(container), "")


def _reference(container):
    url = _url_from(container)
    if not url:
        return None
    dimensions = container if isinstance(container, dict) else {}
    return url, _dimension(dimensions.get("width")), _dimension(dimensions.get("height"))


def _is_animated_url(url):
    return urlsplit(url).path.lower().endswith(_ANIMATED_EXTENSIONS)


def _media(row):
    items = []
    images = row.get("image_list")
    if isinstance(images, list):
        for entry in images:
            if len(items) >= _MAX_MEDIA:
                break
            if not isinstance(entry, dict):
                continue
            refs = {}
            for name in ("origin_url", "medium_url", "thumb_url"):
                ref = _reference(entry.get(name))
                if ref:
                    refs[name] = ref
            full = refs.get("origin_url") or refs.get("medium_url") or refs.get("thumb_url") or _reference(entry)
            if not full:
                continue
            thumb = refs.get("thumb_url") or refs.get("medium_url") or full
            width = full[1] or thumb[1]
            height = full[2] or thumb[2]
            items.append({"type": "animated" if _is_animated_url(full[0]) else "image",
                          "url": full[0], "thumbnail": thumb[0],
                          "width": width, "height": height})
    sticker = row.get("sticker")
    if isinstance(sticker, dict) and len(items) < _MAX_MEDIA:
        static = sticker.get("static_url")
        animate = sticker.get("animate_url")
        static_url = _url_from(static)
        animate_url = _url_from(animate)
        full_url = animate_url or static_url
        if full_url:
            thumb_url = static_url or full_url
            static_w = _dimension(static.get("width")) if isinstance(static, dict) else 0
            static_h = _dimension(static.get("height")) if isinstance(static, dict) else 0
            animate_w = _dimension(animate.get("width")) if isinstance(animate, dict) else 0
            animate_h = _dimension(animate.get("height")) if isinstance(animate, dict) else 0
            width = _dimension(sticker.get("width")) or static_w or animate_w
            height = _dimension(sticker.get("height")) or static_h or animate_h
            animated = bool(animate_url and (animate_url != static_url or _is_animated_url(animate_url)))
            items.append({"type": "sticker", "url": full_url, "thumbnail": thumb_url,
                          "width": width, "height": height, "animated": animated})
    return items[:_MAX_MEDIA]


def _emoji_entries(row):
    raw = row.get("decorated_emoji_info")
    if not isinstance(raw, list):
        return []
    entries = []
    for item in raw[:_MAX_EMOJI]:
        value = item.get("emoji_url") if isinstance(item, dict) else None
        entries.append(tuple(islice(_image_urls(value), 2)))
    return entries


def _segments(text, emoji_urls):
    if not text:
        return []
    if emoji_urls:
        tokens = list(_EMOJI_TOKEN.finditer(text))
        if len(tokens) == len(emoji_urls) and len(tokens) <= _MAX_EMOJI:
            segments = []
            position = 0
            for token, urls in zip(tokens, emoji_urls):
                if token.start() > position:
                    segments.append({"type": "text", "text": text[position:token.start()]})
                segment = {"type": "text", "text": token.group(0)}
                if urls:
                    segment.update(type="emoji", url=urls[0])
                    if len(urls) > 1:
                        segment["fallback"] = urls[1]
                segments.append(segment)
                position = token.end()
            if position < len(text):
                segments.append({"type": "text", "text": text[position:]})
            return segments[:_MAX_SEGMENTS]
    return [{"type": "text", "text": text}]


def _comment(row):
    if not isinstance(row, dict):
        raise CommentsError("response", "评论数据格式异常，请重试")
    try:
        cid = aweme_id(row.get("cid"))
    except (ValueError, TypeError):
        raise CommentsError("response", "评论数据格式异常，请重试") from None
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    text = _text(row.get("text"))
    return {"id": cid, "text": text,
            "author": _text(user.get("nickname"), 120) or "抖音用户",
            "likes": _count(row.get("digg_count")),
            "created_at": _count(row.get("create_time")),
            "location": _text(row.get("ip_label"), 80),
            "reply_count": _count(row.get("reply_comment_total")),
            "segments": _segments(text, _emoji_entries(row)),
            "media": _media(row)}


def _request(aid, cursor, count, comment_id, *, discover=False):
    from reva import playback
    try:
        if discover:
            from reva.discover_session import playback_auth
            _, (library, auth) = playback_auth()
        else:
            library, auth = playback._auth()
    except Exception:
        raise CommentsError("cookie", "无法读取当前账号登录状态，请在设置中检查账号") from None
    from builder.header import HeaderBuilder, HeaderType
    from builder.params import Params
    refer = "https://www.douyin.com/video/" + aid
    headers = HeaderBuilder.build(HeaderType.GET)
    headers.set_referer(refer)
    headers.with_uifid(auth)
    headers.with_bd_readonly(auth)
    params = Params()
    params.add_param("device_platform", "webapp")
    params.add_param("aid", "6383")
    params.add_param("channel", "channel_pc_web")
    params.add_param("item_id" if comment_id else "aweme_id", aid)
    if comment_id:
        params.add_param("comment_id", comment_id)
    params.add_param("cursor", str(cursor))
    params.add_param("count", str(count))
    params.with_platform(auth=auth, url=refer, uifid=not bool(comment_id))
    params.with_a_bogus()
    endpoint = "https://www.douyin.com/aweme/v1/web/comment/list/"
    if comment_id:
        endpoint += "reply/"
    # Comments are outside secsdk PROTECTED_PATHS_GET. The captured reply
    # protocol omits UIFID; signed_url would append it back unconditionally.
    url = endpoint + "?" + params.toString()
    try:
        data, error = library._fetch(auth, url, headers.get())
    except Exception:
        raise CommentsError("cookie", "评论访问受限或登录已失效，请检查账号后重试") from None
    if data is None:
        raise CommentsError("net", "评论请求失败，可能遇到网络或访问限制，请重试")
    return data


def page(aid, cursor="0", count="20", comment_id="", *, discover=False):
    """Return a normalized page. Input errors are ValueError (HTTP 400)."""
    aid = aweme_id(aid)
    cursor = _number(cursor)
    count = _number(count, 50)
    if count < 1:
        raise ValueError("invalid count")
    comment_id = aweme_id(comment_id) if comment_id else ""
    if not _SLOTS.acquire(blocking=False):
        raise CommentsError("busy", "评论请求繁忙，请稍后重试")
    try:
        data = (_request(aid, cursor, count, comment_id, discover=True) if discover else
                _request(aid, cursor, count, comment_id))
        if not isinstance(data, dict) or data.get("status_code") not in (0, None):
            raise CommentsError("response", "评论接口返回异常，请重试")
        rows = data.get("comments")
        if not isinstance(rows, list) or data.get("has_more") not in (0, 1, False, True):
            raise CommentsError("response", "评论数据不完整，请重试")
        try:
            next_cursor = _number(data.get("cursor"))
        except ValueError:
            raise CommentsError("response", "评论分页数据异常，请重试") from None
        more = bool(data["has_more"])
        if more and next_cursor <= cursor:
            raise CommentsError("pagination", "评论分页未前进，请重试")
        if len(rows) > 100:
            raise CommentsError("response", "评论数据超出单页限制，请重试")
        return {"ok": True, "aweme_id": aid, "comment_id": comment_id,
                "comments": [_comment(row) for row in rows],
                "cursor": str(next_cursor), "has_more": more,
                "total": _count(data.get("total"))}
    finally:
        _SLOTS.release()
