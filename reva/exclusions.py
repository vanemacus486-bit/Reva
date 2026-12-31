# -*- coding: utf-8 -*-
"""按用户创建的分类保存移出记录，重建资料库时仍保留选择。"""
from __future__ import annotations

import json
import os
import time
import tempfile
from reva import ledger
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
from reva.paths import DATA
EXCLUDE = DATA / "exclude.json"
# Shared with the manager and playback worker, including independent processes.
# Resolve the path per call so account-scoped imports and temporary fixtures agree.


def _load_raw() -> dict:
    if not EXCLUDE.exists():
        return {}
    try:
        d = json.loads(EXCLUDE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_raw(d: dict) -> None:
    EXCLUDE.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=EXCLUDE.name + ".",
                                         suffix=".tmp", dir=EXCLUDE.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(d, f, ensure_ascii=False, indent=1)
        ledger.replace_file(tmp, EXCLUDE)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def load(tab: str) -> dict:
    """{aweme_id: {at, author, desc}}；坏了就当空表（一份人工黑名单丢了也不致命）。"""
    d = _load_raw().get(tab)
    return d if isinstance(d, dict) else {}


def ids(tab: str) -> set:
    return set(load(tab).keys())


def count(tab: str) -> int:
    return len(load(tab))


def items(tab: str) -> list:
    """[{id, at, author, desc}]，新的在前 —— 页面「设置 → 已移出」列表用。"""
    rows = [dict(v, id=k) for k, v in load(tab).items()]
    rows.sort(key=lambda r: (r.get("at") or ""), reverse=True)
    return rows


def add(aweme_id: str, author: str, desc: str, tab: str) -> int:
    """记一条（重复记不叠加），返回这张表现在的条数。"""
    aid = str(aweme_id or "").strip()
    if not aid:
        raise ValueError("empty aweme_id")
    with ledger.lock_for(EXCLUDE):
        raw = _load_raw()
        book = raw.get(tab) if isinstance(raw.get(tab), dict) else {}
        book[aid] = {
            "at": time.strftime("%Y-%m-%d %H:%M"),
            "author": (author or "")[:60],
            "desc": (desc or "")[:80],
        }
        raw[tab] = book
        _save_raw(raw)
        return len(book)


def remove(aweme_id: str, tab: str) -> int:
    """撤销一条，返回剩下几条。"""
    aid = str(aweme_id or "").strip()
    with ledger.lock_for(EXCLUDE):
        raw = _load_raw()
        book = raw.get(tab)
        if isinstance(book, dict) and aid in book:
            book.pop(aid, None)
            raw[tab] = book
            _save_raw(raw)
        return len(load(tab))


if __name__ == "__main__":
    import argparse
    from douyin_lib import load_categories
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('category', choices=[c[0] for c in load_categories()])
    parser.add_argument('action', nargs='?', choices=['list', 'add', 'rm'], default='list')
    parser.add_argument('id', nargs='?')
    parser.add_argument('author', nargs='?', default='')
    args = parser.parse_args()
    if args.action == 'list':
        for aid, e in load(args.category).items():
            print(aid, e.get('at'), e.get('author'))
    elif not args.id:
        parser.error('请指定作品编号')
    elif args.action == 'add':
        print(add(args.id, args.author, '', args.category))
    else:
        print(remove(args.id, args.category))
