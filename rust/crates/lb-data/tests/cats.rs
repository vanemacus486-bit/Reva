//! `cats.rs` — user-defined categories: `load_categories`, `cat_hits`, `build_categories`.
//! Expected values match the Python implementation (`douyin_lib.py`).

mod util;

use lb_data::cats::{self, CatEntry, Rule};
use lb_data::rows::{self, Row};
use serde_json::{json, Value};
use std::collections::HashSet;
use util::{lib_entry, temp_dir, write};

fn rule_with(
    tags: &[&str],
    kw: &[&str],
    dance: &[&str],
    fit: &[&str],
    neg: &[&str],
    min: i64,
    label: &str,
) -> Rule {
    Rule {
        tags: tags.iter().map(|s| s.to_string()).collect(),
        kw: kw.iter().map(|s| s.to_string()).collect(),
        dance: dance.iter().map(|s| s.to_string()).collect(),
        fit: fit.iter().map(|s| s.to_string()).collect(),
        neg: neg.iter().map(|s| s.to_string()).collect(),
        w_tag: 3,
        w_kw: 3,
        w_dance: 2,
        w_fit: 1,
        min,
        author_score: 1,
        cap: 300,
        hint: String::new(),
        label: label.to_string(),
    }
}

fn entry(key: &str, label: &str, rule: Rule) -> CatEntry {
    CatEntry {
        key: key.to_string(),
        label: label.to_string(),
        rule,
    }
}

/// Build rows through the real loader so the key order matches the builder.
fn loaded(dir: &std::path::Path, name: &str, kind: &str, rows: Vec<Value>) -> Vec<Row> {
    let path = dir.join(name);
    write(&path, &serde_json::to_string(&Value::Array(rows)).unwrap());
    rows::load_rows(&path, kind)
}

fn lib_row(id: &str, seq: i64, desc: &str, author: &str, publish: &str, window: &str) -> Value {
    lib_entry(&[
        ("aweme_id", json!(id)),
        ("seq", json!(seq)),
        ("desc", json!(desc)),
        ("author", json!(author)),
        ("author_uid", json!("1")),
        ("publish", json!(publish)),
        ("digg", json!(1)),
        ("duration_ms", json!(15000)),
        ("url", json!(format!("https://www.douyin.com/video/{id}"))),
        ("cover", json!("")),
        ("collect_window", json!(window)),
        ("like_window", json!(window)),
    ])
}

// ---------------------------------------------------------------------------
// load_categories: no built-in presets, only user categories.json
// ---------------------------------------------------------------------------

#[test]
fn load_categories_without_a_file_returns_nothing() {
    let dir = temp_dir("cats-nofile");
    let got = cats::load_categories(&dir.join("categories.json"));
    assert!(got.is_empty(), "fresh install must start with no preset categories");
}

#[test]
fn load_categories_keeps_order_and_last_duplicate() {
    let dir = temp_dir("cats-order");
    let path = dir.join("categories.json");
    let file = json!({
        "categories": [
            {"id": "knowledge", "label": "知识", "hint": "h", "tags": ["科普"], "cap": 250},
            {"id": "lifestyle", "label": "生活", "dance": ["口播"], "min": 2},
            // skipped: leading underscore / empty / missing / not a dict
            {"id": "_internal", "label": "x"},
            {"id": "  ", "label": "blank"},
            {"label": "no id"},
            "junk",
            // a duplicate id keeps the first position and the last content
            {"id": "lifestyle", "label": "生活2"}
        ]
    });
    write(&path, &serde_json::to_string(&file).unwrap());

    let got = cats::load_categories(&path);
    let keys: Vec<&str> = got.iter().map(|c| c.key.as_str()).collect();
    assert_eq!(keys, vec!["knowledge", "lifestyle"]);

    let knowledge = &got[0];
    assert_eq!(knowledge.label, "知识");
    assert_eq!(knowledge.rule.label, "知识");
    assert_eq!(knowledge.rule.hint, "h");
    assert_eq!(knowledge.rule.tags, vec!["科普".to_string()]);
    assert!(knowledge.rule.kw.is_empty());
    assert!(knowledge.rule.dance.is_empty());
    assert!(knowledge.rule.neg.is_empty());
    assert_eq!(
        (
            knowledge.rule.w_tag,
            knowledge.rule.w_kw,
            knowledge.rule.w_dance,
            knowledge.rule.w_fit
        ),
        (3, 3, 2, 1),
        "defaults for the fields the file omits"
    );
    assert_eq!(
        (knowledge.rule.min, knowledge.rule.author_score, knowledge.rule.cap),
        (3, 1, 250)
    );

    let lifestyle = &got[1];
    assert_eq!(lifestyle.label, "生活2");
    // The later duplicate id replaces the whole entry; omitted fields fall back to defaults.
    assert_eq!(lifestyle.rule.dance, Vec::<String>::new());
    assert_eq!(lifestyle.rule.min, 3);
    assert_eq!(lifestyle.rule.cap, 300, "cap defaults to 300");
    assert_eq!(lifestyle.rule.label, "生活2");
}

#[test]
fn load_categories_coerces_types_like_python() {
    let dir = temp_dir("cats-coerce");
    let path = dir.join("categories.json");
    let file = json!({
        "categories": [
            {"id": "coerced", "label": "强制", "tags": "ab", "kw": [1, true, null],
             "w_tag": "4", "w_kw": 1.9, "min": true, "author_score": null, "cap": "120",
             "hint": null}
        ]
    });
    write(&path, &serde_json::to_string(&file).unwrap());
    let got = cats::load_categories(&path);
    assert_eq!(got.len(), 1, "no preset category is prepended");
    let r = &got[0].rule;
    assert_eq!(
        r.tags,
        vec!["a".to_string(), "b".to_string()],
        "a string iterates as chars"
    );
    assert_eq!(
        r.kw,
        vec!["1".to_string(), "True".to_string(), "None".to_string()]
    );
    assert_eq!(
        (r.w_tag, r.w_kw, r.min, r.author_score, r.cap),
        (4, 1, 1, 1, 120)
    );
    assert_eq!(r.hint, "");
    // label missing -> the id is used
    let dir2 = temp_dir("cats-label");
    let path2 = dir2.join("categories.json");
    write(
        &path2,
        &serde_json::to_string(&json!({"categories": [{"id": "noid"}]})).unwrap(),
    );
    assert_eq!(cats::load_categories(&path2)[0].label, "noid");
}

#[test]
fn load_categories_survives_a_broken_file() {
    let dir = temp_dir("cats-broken");
    let path = dir.join("categories.json");
    write(&path, "{oops");
    assert!(cats::load_categories(&path).is_empty());
    write(&path, "[1,2,3]");
    assert!(cats::load_categories(&path).is_empty());
}

// ---------------------------------------------------------------------------
// cat_hits
// ---------------------------------------------------------------------------

#[test]
fn cat_hits_scores_sorts_and_marks_rows() {
    let dir = temp_dir("cat-hits");
    let rows = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            lib_row(
                "1",
                -1,
                "科普日常 #科普",
                "小雅",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "2",
                -2,
                "普通记录",
                "路人",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "3",
                -3,
                "实验 #实验",
                "实验员",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "4",
                -4,
                "口播 #口播 科普",
                "阿讲",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "5",
                -5,
                "历史 科普 讲解",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "6",
                -6,
                "口播 历史 实验 讲解",
                "讲解员",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "7",
                -7,
                "科普 广告",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );
    let rule = rule_with(
        &["科普", "历史"],
        &["讲解"],
        &["口播"],
        &["实验"],
        &["广告"],
        3,
        "知识",
    );
    let picked = cats::cat_hits(&rows, &rule);

    let got: Vec<(&str, Vec<&str>, &str)> = picked
        .iter()
        .map(|r| {
            (
                r["aweme_id"].as_str().unwrap(),
                r["hit"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_str().unwrap())
                    .collect(),
                r["cat"].as_str().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        got,
        vec![
            ("6", vec!["历史", "讲解", "口播", "实验"], "知识"),
            ("5", vec!["科普", "历史", "讲解"], "知识"),
            ("4", vec!["科普", "口播"], "知识"),
            ("1", vec!["科普"], "知识"),
        ]
    );
    // inputs are not touched by the clone-based version
    assert!(rows[0].get("hit").is_none());
    assert!(rows[0].get("cat").is_none());
    // row 3 (fit only) and row 2 (nothing) never make it; row 7 is negated
    assert!(!picked.iter().any(|r| r["aweme_id"] == json!("3")));
    assert!(!picked.iter().any(|r| r["aweme_id"] == json!("2")));
    assert!(!picked.iter().any(|r| r["aweme_id"] == json!("7")));
}

#[test]
fn cat_hits_requires_tag_or_kw_and_honours_weights() {
    let dir = temp_dir("cat-hits-required");
    let rows = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            // dance only: no tag/kw match -> required_match stays false -> dropped
            lib_row(
                "1",
                -1,
                "口播 打卡",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // kw 讲解 (3) + dance 口播 (2) = 5
            lib_row(
                "2",
                -2,
                "讲解 口播",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // tag 科普 (3) is enough on its own
            lib_row(
                "3",
                -3,
                "科普",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // author name only adds 1 point, never enough alone
            lib_row(
                "4",
                -4,
                "什么都没写",
                "科普员",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // tag 科普 (3) + dance 口播 (2) = 5
            lib_row(
                "5",
                -5,
                "科普 口播",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );
    let rule = rule_with(&["科普"], &["讲解"], &["口播"], &["实验"], &[], 3, "知识");
    let picked = cats::cat_hits(&rows, &rule);
    let ids: Vec<&str> = picked
        .iter()
        .map(|r| r["aweme_id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, vec!["5", "2", "3"]);
    assert_eq!(picked[1]["hit"], json!(["讲解", "口播"]));
    assert_eq!(picked[0]["cat"], json!("知识"));

    // a loose rule still needs a tag or kw match (dance-only row 1 stays out)
    let loose = rule_with(&[], &["讲解"], &["口播"], &[], &[], 1, "松");
    let picked = cats::cat_hits(&rows, &loose);
    let ids: Vec<&str> = picked
        .iter()
        .map(|r| r["aweme_id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, vec!["2"]);
    assert_eq!(picked[0]["cat"], json!("松"));
}

#[test]
fn cat_hits_keeps_at_most_five_hits() {
    let dir = temp_dir("cat-hits-cap");
    let rows = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![lib_row(
            "1",
            -1,
            "一二三四五六",
            "x",
            "2026-07-05 10:00",
            "2026-07-01 ~ 2026-07-10",
        )],
    );
    let rule = rule_with(&["一", "二", "三", "四", "五", "六"], &[], &[], &[], &[], 3, "数字");
    let picked = cats::cat_hits(&rows, &rule);
    assert_eq!(picked[0]["hit"], json!(["一", "二", "三", "四", "五"]));
}

// ---------------------------------------------------------------------------
// build_categories
// ---------------------------------------------------------------------------

#[test]
fn build_categories_shares_one_row_object_between_categories() {
    let dir = temp_dir("build-cats");
    let fav = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            lib_row(
                "1",
                -1,
                "科普 #口播",
                "小雅",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "2",
                -2,
                "什么都没有",
                "路人",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "3",
                -3,
                "科普 口播",
                "小雅",
                "2026-02-05 10:00",
                "2026-01-01 ~ 2026-01-10",
            ),
        ],
    );
    let like = loaded(
        &dir,
        "likes.json",
        "like",
        vec![
            // same id as favorites -> sources collect both
            lib_row(
                "1",
                -1,
                "科普 #口播",
                "小雅",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "4",
                -4,
                "口播 口播",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );

    let alpha = entry(
        "alpha",
        "甲",
        rule_with(&["科普"], &[], &[], &[], &[], 3, "甲"),
    );
    let beta = entry(
        "beta",
        "乙",
        rule_with(&["口播"], &[], &[], &[], &[], 3, "乙"),
    );
    let cats = vec![alpha, beta];

    let bins = cats::build_categories(&fav, &like, &cats, &|_key| HashSet::new());
    let keys: Vec<&str> = bins.keys().map(|s| s.as_str()).collect();
    assert_eq!(keys, vec!["alpha", "beta"]);

    let alpha_ids: Vec<String> = bins["alpha"]
        .iter()
        .map(|s| s.borrow()["aweme_id"].as_str().unwrap().to_string())
        .collect();
    let beta_ids: Vec<String> = bins["beta"]
        .iter()
        .map(|s| s.borrow()["aweme_id"].as_str().unwrap().to_string())
        .collect();
    // seq is negative and sorted ascending: -3 before -1; beta matches the like row too.
    assert_eq!(alpha_ids, vec!["3", "1"]);
    assert_eq!(beta_ids, vec!["4", "3", "1"]);

    // rows 1 and 3 are shared between the two categories (same Rc)
    assert!(std::rc::Rc::ptr_eq(&bins["alpha"][0], &bins["beta"][1]));

    // the LAST category that picked a row owns its `cat` / `hit` values
    let shared = bins["alpha"][0].borrow().clone();
    assert_eq!(shared["cat"], json!("乙"));
    assert_eq!(shared["hit"], json!(["口播"]));
    // row 3 exists only in favorites; its publish month is 2026-02.
    assert_eq!(shared["sources"], json!("收藏"));
    assert_eq!(shared["srcs"], json!(["收藏"]));
    assert_eq!(shared["time_window"], json!("2026-02-01 ~ 2026-02-31"));
    assert_eq!(bins["beta"][0].borrow()["cat"], json!("乙"));

    // key order: original row keys, then time_window, srcs, hit, cat, sources
    let keys: Vec<&str> = shared.keys().map(|s| s.as_str()).collect();
    assert_eq!(
        keys,
        vec![
            "aweme_id",
            "seq",
            "desc",
            "author",
            "author_uid",
            "publish",
            "digg",
            "duration_ms",
            "media_kind",
            "dur",
            "url",
            "cover",
            "window",
            "q",
            "time_window",
            "srcs",
            "hit",
            "cat",
            "sources"
        ]
    );

    // a 7-char publish ("2026-07") still yields a full month window (Python len>=7)
    let dir2 = temp_dir("build-cats-window");
    let fav2 = loaded(
        &dir2,
        "favorites.json",
        "fav",
        vec![lib_row(
            "9",
            -1,
            "科普",
            "a",
            "2026-07",
            "2026-07-01 ~ 2026-07-10",
        )],
    );
    let only = vec![entry(
        "alpha",
        "甲",
        rule_with(&["科普"], &[], &[], &[], &[], 3, "甲"),
    )];
    let bins2 = cats::build_categories(&fav2, &[], &only, &|_| HashSet::new());
    assert_eq!(
        bins2["alpha"][0].borrow()["time_window"],
        json!("2026-07-01 ~ 2026-07-31")
    );
}

#[test]
fn build_categories_drops_excluded_ids_per_category() {
    let dir = temp_dir("build-cats-exclude");
    let fav = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            lib_row(
                "1",
                -1,
                "科普",
                "a",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "2",
                -2,
                "科普",
                "b",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );
    let cats1 = vec![
        entry(
            "alpha",
            "甲",
            rule_with(&["科普"], &[], &[], &[], &[], 3, "甲"),
        ),
        entry(
            "beta",
            "乙",
            rule_with(&["科普"], &[], &[], &[], &[], 3, "乙"),
        ),
    ];
    // only "alpha" has a removal ledger
    let excluded = |key: &str| -> HashSet<String> {
        if key == "alpha" {
            ["1".to_string()].into_iter().collect()
        } else {
            HashSet::new()
        }
    };
    let bins = cats::build_categories(&fav, &[], &cats1, &excluded);
    let ids = |v: &Vec<cats::SharedRow>| -> Vec<String> {
        v.iter()
            .map(|s| s.borrow()["aweme_id"].as_str().unwrap().to_string())
            .collect()
    };
    assert_eq!(ids(&bins["alpha"]), vec!["2"]);
    assert_eq!(ids(&bins["beta"]), vec!["2", "1"]);
}

#[test]
fn build_categories_of_an_empty_install_is_empty() {
    let dir = temp_dir("build-cats-empty");
    let rules = cats::load_categories(&dir.join("categories.json"));
    assert!(rules.is_empty());
    let bins = cats::build_categories(&[], &[], &rules, &|_| HashSet::new());
    assert!(bins.is_empty());

    let with_rule = vec![entry(
        "alpha",
        "甲",
        rule_with(&["科普"], &[], &[], &[], &[], 3, "甲"),
    )];
    let bins = cats::build_categories(&[], &[], &with_rule, &|_| HashSet::new());
    assert_eq!(bins.len(), 1);
    assert!(bins["alpha"].is_empty());
}
