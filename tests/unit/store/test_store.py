import sqlite3

import pytest

from lantern.config import DEFAULTS, ConfigError, load_config
from lantern.store import Store, StoreError

TABLES = {"recipes", "evidence", "alerts", "reactions", "items", "item_ids", "item_sources"}


def must(x):
    assert x is not None
    return x


def names(db):
    con = sqlite3.connect(db)
    try:
        return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    finally:
        con.close()


def test_open_creates_every_table_and_the_folder(tmp_path):
    db = tmp_path / "deep" / "er" / "lantern.db"
    Store(db).close()
    assert TABLES <= names(db)


def test_open_twice_keeps_the_data(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "https://e.org", "v", "ex")
    s.close()
    s2 = Store(tmp_path / "l.db")
    got = s2.get_evidence(eid)
    assert got is not None and got["value"] == "v"


def test_evidence_row_has_the_brief_columns_and_a_content_hash(tmp_path):
    s = Store(tmp_path / "l.db")
    a = s.add_evidence("r", "https://e.org", "v", "excerpt")
    b = s.add_evidence("r", "https://e.org", "v", "excerpt")
    ev = must(s.get_evidence(a))
    assert {"recipe", "time", "url", "value", "excerpt", "hash"} <= set(ev)
    assert len(ev["hash"]) == 64 and ev["hash"] == must(s.get_evidence(b))["hash"] and a != b
    assert ev["screened"] == "unscreened"


def test_evidence_is_append_only(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "u", "v", "e")
    with pytest.raises(StoreError, match="append-only"):
        s.raw_execute("update evidence set value='x' where id=?", (eid,))
    with pytest.raises(StoreError, match="append-only"):
        s.raw_execute("delete from evidence where id=?", (eid,))
    assert must(s.get_evidence(eid))["value"] == "v"


def test_get_evidence_unknown_id_is_none(tmp_path):
    assert Store(tmp_path / "l.db").get_evidence(999) is None


def test_alert_needs_real_evidence(tmp_path):
    s = Store(tmp_path / "l.db")
    with pytest.raises(StoreError):
        s.add_alert("r", 12345, nonce="n")


def test_first_reaction_counts_second_is_refused_not_replaced(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "u", "v", "e")
    aid = s.add_alert("r", eid, nonce="n1")
    assert s.add_reaction(aid, "not") is True
    assert s.add_reaction(aid, "useful") is False
    assert must(s.get_reaction(aid))["action"] == "not"


def test_reaction_for_an_unknown_alert_or_action_is_refused(tmp_path):
    s = Store(tmp_path / "l.db")
    with pytest.raises(StoreError):
        s.add_reaction(77, "useful")
    eid = s.add_evidence("r", "u", "v", "e")
    aid = s.add_alert("r", eid, nonce="n")
    with pytest.raises(StoreError):
        s.add_reaction(aid, "love")


def test_alert_keeps_its_nonce_and_status(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "u", "v", "e")
    aid = s.add_alert("r", eid, nonce="abc", status="pushed")
    a = must(s.get_alert(aid))
    assert (a["nonce"], a["status"], a["recipe"], a["evidence_id"]) == ("abc", "pushed", "r", eid)


def test_sync_recipes_inserts_updates_and_keeps_names_unique(tmp_path):
    from lantern.recipes import load_recipe_text
    s = Store(tmp_path / "l.db")
    r = load_recipe_text("name: a\nsource: {type: rss, url: 'https://e.org/f'}\nevery: 1h\nwhen: changed\n")
    s.sync_recipes([r])
    s.sync_recipes([r])
    assert s.recipe_names() == ["a"]


def test_a_path_that_is_a_folder_is_a_clear_error(tmp_path):
    with pytest.raises(StoreError, match="database"):
        Store(tmp_path)


def test_items_and_sources_one_item_two_sources(tmp_path):
    s = Store(tmp_path / "l.db")
    e1 = s.add_evidence("r", "u1", "v", "e")
    e2 = s.add_evidence("r", "u2", "v", "e")
    item = s.add_item("Title", ids=["arxiv:2401.00001"])
    s.add_item_source(item, e1, "https://arxiv.org/abs/2401.00001", "arxiv")
    s.add_item_source(item, e2, "https://lab.example/blog", "lab-blog")
    assert len(s.item_sources(item)) == 2
    assert s.item_id_for_key("arxiv:2401.00001") == item


def test_an_id_key_belongs_to_one_item(tmp_path):
    s = Store(tmp_path / "l.db")
    s.add_item("A", ids=["arxiv:1"])
    with pytest.raises(StoreError):
        s.add_item("B", ids=["arxiv:1"])


def test_config_defaults_and_overrides(tmp_path):
    assert load_config(tmp_path)["seen_title_threshold"] == DEFAULTS["seen_title_threshold"] == 0.9
    (tmp_path / "config.yaml").write_text("seen_title_threshold: 0.95\n")
    assert load_config(tmp_path)["seen_title_threshold"] == 0.95


@pytest.mark.parametrize("text", ["seen_title_threshold: 1.5\n", "seen_title_threshold: high\n", "seen_title_threshold: 0\n", "bogus: 1\n", "- a\n", "seen_title_threshold: 0.9\nseen_title_threshold: 0.8\n"])
def test_bad_config_is_a_clear_error(tmp_path, text):
    (tmp_path / "config.yaml").write_text(text)
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_a_refused_item_leaves_no_half_written_row(tmp_path):
    s = Store(tmp_path / "l.db")
    s.add_item("A", ids=["arxiv:1"])
    with pytest.raises(StoreError):
        s.add_item("B", ids=["arxiv:2", "arxiv:1"])
    assert s.table_count("items") == 1 and s.item_id_for_key("arxiv:2") is None


def test_unknown_status_and_table_are_refused(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "u", "v", "e")
    with pytest.raises(StoreError):
        s.add_alert("r", eid, status="shouting")
    with pytest.raises(StoreError):
        s.table_count("evidence; drop table alerts")


def test_a_parent_that_is_a_file_is_a_clear_error(tmp_path):
    (tmp_path / "f").write_text("x")
    with pytest.raises(StoreError, match="database"):
        Store(tmp_path / "f" / "l.db")


def test_evidence_with_no_value_is_kept_as_no_data(tmp_path):
    s = Store(tmp_path / "l.db")
    eid = s.add_evidence("r", "u", None, "fetch failed")
    assert must(s.get_evidence(eid))["value"] is None


def test_home_follows_the_environment(monkeypatch, tmp_path):
    from lantern.config import home
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path / "h"))
    assert home() == tmp_path / "h"


def test_an_empty_config_file_means_defaults(tmp_path):
    (tmp_path / "config.yaml").write_text("")
    assert load_config(tmp_path)["seen_title_threshold"] == 0.9
