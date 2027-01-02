# -*- coding: utf-8 -*-
"""管理账号的自定义分类规则，并安排离线重建。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from reva.ledger import lock_for
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
from reva.paths import ACCOUNT, CATEGORIES, DATA, HOME
FILE = CATEGORIES
LOG = DATA / "cats_rebuild.log"

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
RESERVED_CATEGORY_IDS = frozenset({
    "fav", "like", "bin", "follow", "recent", "clips", "locallikes", "downloads", "one",
    "constructor", "prototype",
})
WORDS = ("tags", "kw", "dance", "fit", "neg")
NUMS = ("w_tag", "w_kw", "w_dance", "w_fit", "min", "author_score", "cap")
DEFAULTS = {"w_tag": 3, "w_kw": 3, "w_dance": 2, "w_fit": 1,
            "min": 3, "author_score": 1, "cap": 300}

DOC = ("Bridge 分类规则。每个分类对象包含：id（页面 tab 子标签 key，必须唯一，小写字母/数字/下划线/短横）、"
       "label（显示名）、tags/kw/dance/fit（可选词表，子串匹配）、neg（否定词，命中一票否决）、"
       "w_tag/w_kw/w_dance/w_fit（权重）、min（总分门槛，默认 3）、author_score（作者名命中加分）、"
       "cap（每批上限）、hint（一句话说明）。所有词表都做小写子串匹配。"
       "页面里「分类」行右侧的「规则」按钮可直接改这份文件，保存后自动重建。")
# ThreadingHTTPServer 会在不同线程上同时处理页面写入：整个读-改-写要串行
_LOCK = threading.RLock()
_rebuild_thread = None
_rebuild_pending = False


def _load_file() -> dict:
    """读 categories.json；不存在 / 坏了 → 空表（不让页面编辑功能被一个坏文件卡死）。"""
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cats = raw.get("categories")
            if not isinstance(cats, list):
                raw["categories"] = []
            return raw
    except Exception:
        pass
    return {"categories": []}


def _save_file(raw: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    raw.setdefault("_doc", DOC)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=FILE.name + ".",
                                         suffix=".tmp", dir=FILE.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(raw, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, FILE)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _entry(cid: str, label: str, rule: dict) -> dict:
    """把 (key, label, rule) 摊平成页面表单能直接用的对象（不丢字段、顺序稳定）。"""
    out = {"id": cid, "label": label or cid,
           "hint": rule.get("hint") or ""}
    for f in WORDS:
        v = rule.get(f)
        out[f] = [str(x) for x in v] if isinstance(v, (list, tuple)) else []
    for f in NUMS:
        try:
            out[f] = int(rule.get(f, DEFAULTS[f]))
        except Exception:
            out[f] = DEFAULTS[f]
    return out


def state() -> list:
    """Return account rules for the rule editor."""
    import douyin_lib as dl
    return [_entry(key, label, rule) for key, label, rule in dl.load_categories(FILE)]


def _find(cid: str):
    for e in state():
        if e["id"] == cid:
            return e
    return None


def _norm_id(v) -> str:
    cid = str(v or "").strip().lower()
    if not ID_RE.fullmatch(cid):
        raise ValueError("分类 key 只能用小写字母 / 数字 / 下划线 / 短横，1-32 位")
    if cid in RESERVED_CATEGORY_IDS:
        raise ValueError("分类 key 与保留名称冲突")
    return cid


def _words(v) -> list:
    """词表：接受数组，也接受「逗号 / 顿号 / 换行」分隔的字符串（页面 textarea 原样传）。"""
    if v is None:
        return []
    if isinstance(v, str):
        parts = re.split(r"[,，、\n\r\t]+", v)
    elif isinstance(v, (list, tuple)):
        parts = list(v)
    else:
        parts = [v]
    out, seen = [], set()
    for p in parts:
        t = str(p or "").strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t[:40])
    return out[:400]


def _num(field, v) -> int:
    try:
        n = int(float(str(v).strip()))
    except Exception:
        n = DEFAULTS[field]
    if field == "cap":
        return max(20, min(2000, n))
    if field == "min":
        return max(1, min(500, n))
    return max(0, min(100, n))


def save(payload: dict) -> dict:
    """Merge the supplied fields into the current rule and save it."""
    cid = _norm_id(payload.get("id"))
    with lock_for(FILE.parent / "douyin_data" / "exclude.json"), _LOCK:
        return _save_rule(cid, payload)


def _draft_rule(cid, payload):
    cur = _find(cid) or {"id": cid, "label": cid, "hint": "",
                         **{f: [] for f in WORDS}, **DEFAULTS}
    entry = dict(cur)
    if payload.get("label") is not None:
        lab = str(payload["label"]).strip()[:24]
        entry["label"] = lab or cid
    if payload.get("hint") is not None:
        entry["hint"] = str(payload["hint"]).strip()[:300]
    for f in WORDS:
        if f in payload:
            entry[f] = _words(payload[f])
    for f in NUMS:
        if f in payload:
            entry[f] = _num(f, payload[f])
    return entry


def _save_rule(cid, payload):
    entry = _draft_rule(cid, payload)
    raw = _load_file()
    cats = [c for c in raw.get("categories", []) if isinstance(c, dict)]
    row = {"id": cid, "label": entry["label"], "hint": entry["hint"]}
    for f in WORDS:
        row[f] = entry[f]
    for f in NUMS:
        row[f] = entry[f]
    for i, c in enumerate(cats):
        if str(c.get("id") or "").strip() == cid:
            cats[i] = row
            break
    else:
        cats.append(row)
    raw["categories"] = cats
    _save_file(raw)
    return _find(cid) or entry


def preview(payload: dict) -> dict:
    """Read account-scoped inputs using the builder's normalization and scorer."""
    from reva import exclusions
    import douyin_lib as dl

    cid = _norm_id(payload.get("id"))
    with _LOCK:
        rule = _draft_rule(cid, payload)
    fav = dl.load_rows(DATA / "favorites.json", "fav")
    like = dl.load_rows(DATA / "likes.json", "like")
    dl.move_to_bin(fav, like)
    removed = exclusions.ids(cid)
    # The builder uses the first occurrence of each ID, with favorites first.
    rows = {}
    for source in (fav, like):
        for row in source:
            aid = row["aweme_id"]
            if aid not in removed:
                rows.setdefault(aid, row)
    if payload.get("suggestions") is True:
        return {"suggestions": _suggestions(rows.values(), rule)}

    hits = dl._cat_hits(rows.values(), rule)
    return {"count": len(hits), "samples": [
        {"id": row["aweme_id"], "title": row["desc"], "author": row["author"], "hit": row["hit"]}
        for row in hits[:5]
    ]}


_HASHTAG = re.compile(r"[#＃]([^\W_][\w-]{1,39})")
_TITLE_WORD = re.compile(r"[^\W_]+")


def _suggestions(rows, rule):
    """Rank terms by distinct works, preferring the draft name when present."""
    tags, words = Counter(), Counter()
    label = rule["label"].lower()
    named = len(label) >= 2 and label != rule["id"] and _words(label) == [label]
    used = {term.lower() for term in rule["tags"] + rule["kw"]}
    for row in rows:
        desc = row["desc"].lower()
        tags.update(set(_HASHTAG.findall(desc)))
        title = _HASHTAG.sub(" ", desc)
        tokens = {term for term in _TITLE_WORD.findall(title) if 2 <= len(term) <= 20}
        if named and label in title:
            tokens.add(label)
        words.update(tokens)
    candidates = [
        (term, count, source)
        for source, counts in (("tag", tags), ("title", words))
        for term, count in counts.items()
        if term not in used and (source == "tag" or (term not in tags and (count >= 2 or term == label)))
    ]
    candidates.sort(key=lambda item: (
        not (named and label in item[0]),
        -item[1], item[2], item[0],
    ))
    return [{"term": term, "count": count, "source": source}
            for term, count, source in candidates[:8]]


def delete(cid) -> dict:
    """Remove a user rule from the account."""
    cid = _norm_id(cid)
    with lock_for(FILE.parent / "douyin_data" / "exclude.json"), _LOCK:
        raw = _load_file()
        cats = [c for c in raw.get("categories", []) if isinstance(c, dict)]
        keep = [c for c in cats if str(c.get("id") or "").strip() != cid]
        removed = len(keep) != len(cats)
        if removed:
            raw["categories"] = keep
            _save_file(raw)
    return {"ok": True, "removed": removed, "id": cid, "cats": state()}


def rebuild() -> bool:
    """Queue a build even when a prior build already read an older rule set."""
    global _rebuild_pending, _rebuild_thread
    with _LOCK:
        _rebuild_pending = True
        if _rebuild_thread is not None:
            return False
        _rebuild_thread = threading.Thread(target=_run_rebuilds, daemon=True)
        _rebuild_thread.start()
        return True


def _run_rebuilds():
    global _rebuild_pending, _rebuild_thread
    while True:
        with _LOCK:
            if not _rebuild_pending:
                _rebuild_thread = None
                return
            _rebuild_pending = False
        try:
            _rebuild_once()
        except Exception:
            import logging
            logging.getLogger(__name__).exception("分类规则重建失败")


def _rebuild_once():
    from contextlib import ExitStack
    from reva.accounts import operation_lock

    deadline = time.monotonic() + 120
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(operation_lock(HOME))
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.25)
        args = (["-m", "reva.account_worker", "rebuild"] if ACCOUNT != "legacy"
                else ["douyin_lib.py", "--no-covers"])
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("ab") as log:
            subprocess.run([sys.executable, "-B", *args], cwd=HERE, check=True,
                           stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


if __name__ == "__main__":
    # 命令行自检：列规则 / 改一条 / 删一条
    a = sys.argv[1:]
    if not a:
        for e in state():
            print("{id:14s} {label}  tags={t} kw={k} neg={n} w={w_tag}/{w_kw}/{w_dance}/{w_fit} min={min} cap={cap}".format(
                id=e["id"], label=e["label"], t=len(e["tags"]), k=len(e["kw"]), n=len(e["neg"]),
                w_tag=e["w_tag"], w_kw=e["w_kw"], w_dance=e["w_dance"], w_fit=e["w_fit"],
                min=e["min"], cap=e["cap"]))
        sys.exit(0)
    if a[0] == "rm" and len(a) > 1:
        print(delete(a[1]))
    elif a[0] == "rebuild":
        _rebuild_once()
    else:
        print(__doc__)
