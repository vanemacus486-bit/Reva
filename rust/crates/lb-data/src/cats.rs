//! Category rules + scoring (port of `douyin_lib.py` CATEGORIES /
//! `load_categories` / `_cat_hits` / `build_categories`).
//!
//! Shared-object semantics matter: in Python every category picks from the same
//! row dict objects, so `hit` / `cat` on a row shared by two categories end up
//! holding the last category's values. Rows are therefore shared via `Rc<RefCell>`.

use crate::rows::{int_of, py_str, py_str_or_empty, truthy, Row};
use indexmap::IndexMap;
use regex::Regex;
use serde_json::{Map, Value};
use std::cell::RefCell;
use std::collections::HashSet;
use std::path::Path;
use std::rc::Rc;

pub type SharedRow = Rc<RefCell<Row>>;

#[derive(Clone, Debug)]
pub struct Rule {
    pub tags: Vec<String>,
    pub kw: Vec<String>,
    pub dance: Vec<String>,
    pub fit: Vec<String>,
    pub neg: Vec<String>,
    pub w_tag: i64,
    pub w_kw: i64,
    pub w_dance: i64,
    pub w_fit: i64,
    pub min: i64,
    pub author_score: i64,
    pub cap: i64,
    pub hint: String,
    pub label: String,
}

impl Default for Rule {
    fn default() -> Self {
        Rule {
            tags: vec![],
            kw: vec![],
            dance: vec![],
            fit: vec![],
            neg: vec![],
            w_tag: 3,
            w_kw: 3,
            w_dance: 2,
            w_fit: 1,
            min: 3,
            author_score: 1,
            cap: 300,
            hint: String::new(),
            label: String::new(),
        }
    }
}

#[derive(Clone, Debug)]
pub struct CatEntry {
    pub key: String,
    pub label: String,
    pub rule: Rule,
}

// ---------------------------------------------------------------------------
// load_categories
// ---------------------------------------------------------------------------

/// `rule[f]` for a word list: missing / null → `[]`; a JSON string iterates as
/// its characters in Python, so mirror that; numbers are stringified.
fn words_field(v: Option<&Value>) -> Vec<String> {
    match v {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) => items.iter().map(py_str).collect(),
        Some(Value::String(s)) => s.chars().map(|c| c.to_string()).collect(),
        Some(other) => vec![py_str(other)],
    }
}

/// `rule[f]` for one of the numeric fields: keep the JSON number, coerce
/// strings/bools, fall back to `default` for anything else.
fn num_field(v: Option<&Value>, default: i64) -> i64 {
    match v {
        None | Some(Value::Null) => default,
        Some(Value::Bool(b)) => {
            if *b {
                1
            } else {
                0
            }
        }
        Some(Value::Number(n)) => int_of(Some(&Value::Number(n.clone()))),
        Some(Value::String(s)) => s
            .trim()
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .map(|f| f.trunc() as i64)
            .unwrap_or(default),
        _ => default,
    }
}

/// A user rule from `categories.json`: defaults filled in for missing fields.
fn user_rule(label: &str, obj: &Map<String, Value>) -> Rule {
    let mut r = Rule::default();
    r.tags = words_field(obj.get("tags"));
    r.kw = words_field(obj.get("kw"));
    r.dance = words_field(obj.get("dance"));
    r.fit = words_field(obj.get("fit"));
    r.neg = words_field(obj.get("neg"));
    r.w_tag = num_field(obj.get("w_tag"), 3);
    r.w_kw = num_field(obj.get("w_kw"), 3);
    r.w_dance = num_field(obj.get("w_dance"), 2);
    r.w_fit = num_field(obj.get("w_fit"), 1);
    r.min = num_field(obj.get("min"), 3);
    r.author_score = num_field(obj.get("author_score"), 1);
    r.cap = num_field(obj.get("cap"), 300);
    r.hint = match obj.get("hint") {
        None | Some(Value::Null) => String::new(),
        Some(v) => py_str(v),
    };
    r.label = label.to_string();
    r
}

/// Load only user-defined categories from `categories.json` (no built-in presets).
pub fn load_categories(categories_file: &Path) -> Vec<CatEntry> {
    let mut merged: IndexMap<String, CatEntry> = IndexMap::new();

    let raw = lb_core::jsonio::read_json(categories_file).ok().flatten();
    let user_cats: Vec<Value> = raw
        .as_ref()
        .and_then(|v| match v {
            Value::Object(o) => o.get("categories"),
            _ => None,
        })
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();

    for c in &user_cats {
        let obj = match c {
            Value::Object(o) => o,
            _ => continue,
        };
        if !obj.get("id").map(truthy).unwrap_or(false) {
            continue;
        }
        let cid = py_str(obj.get("id").unwrap()).trim().to_string();
        if cid.is_empty() || cid.starts_with('_') {
            continue;
        }
        let label = match obj.get("label") {
            None => cid.clone(),
            Some(v) => py_str(v),
        };
        let rule = user_rule(&label, obj);
        merged.insert(
            cid.clone(),
            CatEntry {
                key: cid,
                label,
                rule,
            },
        );
    }

    merged.into_values().collect()
}

// ---------------------------------------------------------------------------
// scoring (_cat_hits)
// ---------------------------------------------------------------------------

/// Lower-cased word lists, computed once per rule.
struct Lowered {
    tags: Vec<String>,
    kws: Vec<String>,
    dncs: Vec<String>,
    fits: Vec<String>,
    negs: Vec<String>,
}

impl Lowered {
    fn new(rule: &Rule) -> Lowered {
        let low = |v: &[String]| v.iter().map(|t| t.to_lowercase()).collect::<Vec<String>>();
        Lowered {
            tags: low(&rule.tags),
            kws: low(&rule.kw),
            dncs: low(&rule.dance),
            fits: low(&rule.fit),
            negs: low(&rule.neg),
        }
    }
}

/// `(hits, score, strong)` when the row passes the rule, else `None`.
fn score(desc: &str, author: &str, rule: &Rule, l: &Lowered) -> Option<(Vec<String>, i64, bool)> {
    let mut hits: Vec<String> = Vec::new();
    let mut score = 0i64;
    let mut required_match = false;

    for t in &l.tags {
        if desc.contains(t.as_str()) {
            score += rule.w_tag;
            required_match = true;
            hits.push(t.clone());
        }
    }
    for t in &l.kws {
        // 同一段词不重复计
        if !desc.contains(t.as_str()) || hits.iter().any(|h| h == t) {
            continue;
        }
        score += rule.w_kw;
        required_match = true;
        hits.push(t.clone());
    }
    for t in &l.dncs {
        if desc.contains(t.as_str()) && !hits.iter().any(|h| h == t) {
            score += rule.w_dance;
            hits.push(t.clone());
        }
    }
    for t in &l.fits {
        if desc.contains(t.as_str()) && !hits.iter().any(|h| h == t) {
            score += rule.w_fit;
            hits.push(t.clone());
        }
    }
    let in_author = l
        .tags
        .iter()
        .chain(l.kws.iter())
        .chain(l.dncs.iter())
        .chain(l.fits.iter())
        .any(|t| author.contains(t.as_str()));
    if in_author {
        score += rule.author_score;
    }
    if !required_match || score < rule.min {
        return None;
    }
    if l.negs.iter().any(|t| desc.contains(t.as_str())) {
        return None;
    }
    // 标题里直接出现标签或附加词的排前面
    let strong = l
        .tags
        .iter()
        .chain(l.dncs.iter())
        .any(|t| desc.contains(t.as_str()));
    Some((hits, score, strong))
}

fn hit_value(hits: &[String]) -> Value {
    Value::Array(
        hits.iter()
            .take(5)
            .map(|h| Value::String(h.clone()))
            .collect(),
    )
}

/// Score rows against one rule; returns clones with `hit`/`cat` set, sorted.
pub fn cat_hits(rows: &[Row], rule: &Rule) -> Vec<Row> {
    let l = Lowered::new(rule);
    let mut picked: Vec<((i64, i64, i64), Row)> = Vec::new();
    for r in rows.iter() {
        let desc = py_str_or_empty(r.get("desc")).to_lowercase();
        let author = py_str_or_empty(r.get("author")).to_lowercase();
        let Some((hits, score, strong)) = score(&desc, &author, rule, &l) else {
            continue;
        };
        let mut row = r.clone();
        row.insert("hit".to_string(), hit_value(&hits));
        row.insert("cat".to_string(), Value::String(rule.label.clone()));
        let seq = int_of(row.get("seq"));
        picked.push(((if strong { -1 } else { 0 }, -score, seq), row));
    }
    picked.sort_by(|a, b| a.0.cmp(&b.0));
    picked.into_iter().map(|(_, row)| row).collect()
}

/// Shared-row version used by the builder.
pub fn cat_hits_shared(rows: &[SharedRow], rule: &Rule) -> Vec<SharedRow> {
    let l = Lowered::new(rule);
    if l.tags.is_empty() && l.kws.is_empty() {
        return Vec::new();
    }
    // A literal tag or keyword must be present before the row can score.
    // The scorer still handles duplicate and overlapping terms in rule order.
    let terms = l
        .tags
        .iter()
        .chain(&l.kws)
        .map(|term| regex::escape(term))
        .collect::<Vec<_>>()
        .join("|");
    let required_text = Regex::new(&terms).ok();
    let mut picked: Vec<((i64, i64, i64), SharedRow)> = Vec::new();
    for sr in rows.iter() {
        let (hits, score, strong, seq) = {
            let r = sr.borrow();
            let desc = py_str_or_empty(r.get("desc")).to_lowercase();
            if required_text.as_ref().is_some_and(|re| !re.is_match(&desc)) {
                continue;
            }
            let author = py_str_or_empty(r.get("author")).to_lowercase();
            let Some((hits, score, strong)) = score(&desc, &author, rule, &l) else {
                continue;
            };
            (hits, score, strong, int_of(r.get("seq")))
        };
        {
            let mut r = sr.borrow_mut();
            r.insert("hit".to_string(), hit_value(&hits));
            r.insert("cat".to_string(), Value::String(rule.label.clone()));
        }
        picked.push((((if strong { -1 } else { 0 }), -score, seq), sr.clone()));
    }
    picked.sort_by(|a, b| a.0.cmp(&b.0));
    picked.into_iter().map(|(_, row)| row).collect()
}

// ---------------------------------------------------------------------------
// build_categories
// ---------------------------------------------------------------------------

/// Build every category's pick list. `excluded(key)` returns the ids removed
/// from that category's pool (the account's `exclude.json` ledger).
pub fn build_categories(
    fav: &[Row],
    like: &[Row],
    cats: &[CatEntry],
    excluded: &dyn Fn(&str) -> HashSet<String>,
) -> IndexMap<String, Vec<SharedRow>> {
    // One shared row per aweme_id (favorites first), `srcs` collecting sources.
    let mut by_id: IndexMap<String, SharedRow> = IndexMap::new();
    let mut order: Vec<String> = Vec::new();
    for (rows, src) in [(fav, "收藏"), (like, "喜欢")] {
        for r in rows {
            let aid = match r.get("aweme_id") {
                Some(Value::String(s)) => s.clone(),
                Some(other) => py_str(other),
                None => continue,
            };
            if let Some(existing) = by_id.get(&aid) {
                let mut row = existing.borrow_mut();
                match row.get_mut("srcs") {
                    Some(Value::Array(a)) => a.push(Value::String(src.to_string())),
                    _ => {
                        row.insert(
                            "srcs".to_string(),
                            Value::Array(vec![Value::String(src.to_string())]),
                        );
                    }
                }
                continue;
            }
            let mut row = r.clone();
            // window 用发布月份：'2026-12-14 20:44' -> '2026-12-01 ~ 2026-12-31'
            let t = py_str_or_empty(row.get("publish")).replace(' ', "-");
            let time_window = if t.chars().count() >= 7 {
                let head: String = t.chars().take(7).collect();
                format!("{head}-01 ~ {head}-31")
            } else {
                "时间未知".to_string()
            };
            row.insert("time_window".to_string(), Value::String(time_window));
            row.insert(
                "srcs".to_string(),
                Value::Array(vec![Value::String(src.to_string())]),
            );
            by_id.insert(aid.clone(), Rc::new(RefCell::new(row)));
            order.push(aid);
        }
    }
    let base: Vec<SharedRow> = order.iter().filter_map(|a| by_id.get(a).cloned()).collect();

    let mut bins: IndexMap<String, Vec<SharedRow>> = IndexMap::new();
    for cat in cats {
        // 每个分类 key 各自摘掉自己账本里「移出」过的 id
        let gone = excluded(&cat.key);
        let pool: Vec<SharedRow> = if gone.is_empty() {
            base.clone()
        } else {
            base.iter()
                .filter(|sr| {
                    let r = sr.borrow();
                    let aid = match r.get("aweme_id") {
                        Some(Value::String(s)) => s.clone(),
                        Some(other) => py_str(other),
                        None => String::new(),
                    };
                    !gone.contains(&aid)
                })
                .cloned()
                .collect()
        };
        let picked = cat_hits_shared(&pool, &cat.rule);
        for sr in &picked {
            let sources = {
                let r = sr.borrow();
                match r.get("srcs") {
                    Some(Value::Array(a)) => a
                        .iter()
                        .map(|v| match v {
                            Value::String(s) => s.clone(),
                            other => py_str(other),
                        })
                        .collect::<Vec<String>>()
                        .join("+"),
                    _ => String::new(),
                }
            };
            sr.borrow_mut()
                .insert("sources".to_string(), Value::String(sources));
        }
        bins.insert(cat.key.clone(), picked);
    }
    bins
}
