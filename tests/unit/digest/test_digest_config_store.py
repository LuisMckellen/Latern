"""The two small things the digest added elsewhere: the `eule_port` config key and the store's recipe source types."""
from pathlib import Path

import pytest
from kit.digest_kit import shipped

from lantern.config import ConfigError, digests_dir, load_config
from lantern.store import Store


def cfg_with(tmp_path: Path, text: str) -> dict:
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
    return load_config(tmp_path)


def test_the_default_eule_port_is_8600_and_a_whole_number_in_range_is_taken(tmp_path: Path) -> None:
    assert load_config(tmp_path)["eule_port"] == 8600
    assert cfg_with(tmp_path, "eule_port: 8601\n")["eule_port"] == 8601
    assert cfg_with(tmp_path, "eule_port: 65535\n")["eule_port"] == 65535
    assert cfg_with(tmp_path, "eule_port: 1\n")["eule_port"] == 1


@pytest.mark.parametrize("value", ["0", "65536", "-1", "'8600'", "86.5", "true", "[8600]", "null"])
def test_a_port_that_is_not_a_whole_number_from_1_to_65535_is_refused(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match="eule_port must be a whole number from 1 to 65535"):
        cfg_with(tmp_path, f"eule_port: {value}\n")


def test_the_digests_folder_is_beside_the_briefs(tmp_path: Path) -> None:
    assert digests_dir(tmp_path) == tmp_path / "digests"


def test_the_store_reports_each_recipes_source_type(tmp_path: Path) -> None:
    s = Store(tmp_path / "l.db")
    s.sync_recipes(list(shipped().values()))
    kinds = s.recipe_source_types()
    assert kinds["paper-radar"] == "arxiv" and kinds["deepmind"] == "rss" and kinds["anthropic"] == "webpage" and kinds["deadlines"] != "arxiv"


def test_a_source_that_cannot_be_read_is_an_empty_type_not_an_error(tmp_path: Path) -> None:
    s = Store(tmp_path / "l.db")
    s.sync_recipes([shipped()["paper-radar"]])
    s.con.execute("update recipes set source=?", ("{not json",))
    assert s.recipe_source_types() == {"paper-radar": ""}
    s.con.execute("update recipes set source=?", ('["a list"]',))
    assert s.recipe_source_types() == {"paper-radar": ""}
