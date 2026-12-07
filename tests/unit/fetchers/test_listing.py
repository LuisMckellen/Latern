"""The Hugging Face file listing -> one entry per model file. The listing is untrusted JSON: junk gives no data or a skipped file, never a wrong tag."""
import json

import pytest

from lantern.fetchers.base import NoData
from lantern.fetchers.listing import SOURCE_DEFAULTS, fit_tag, parse_listing, listing_url

SRC = {"type": "huggingface", "repo": "acme/Model-9B-GGUF"}
GB = 10**9


def f(path: str, size: int, lfs: bool = True, kind: str = "file") -> dict:
    d: dict = {"type": kind, "path": path, "oid": "x", "size": 134 if lfs else size}
    if lfs:
        d["lfs"] = {"oid": "y", "size": size, "pointerSize": 134}
    return d


def listing(*files: dict) -> str:
    return json.dumps(list(files))


def test_one_entry_per_gguf_file_with_size_tag_and_link() -> None:
    entries = parse_listing(listing(f("Model-9B-Q4_K_M.gguf", int(6.1 * GB)), f("README.md", 900, lfs=False), f("Model-9B-Q8_0.gguf", 9 * GB)), SRC)
    assert [e.key for e in entries] == ["Model-9B-Q4_K_M.gguf", "Model-9B-Q8_0.gguf"]
    assert entries[0].title == "Model-9B-Q4_K_M, 6.1 GB, fits now"
    assert entries[1].title == "Model-9B-Q8_0, 9.0 GB, fits later"
    assert entries[0].url == "https://huggingface.co/acme/Model-9B-GGUF/blob/main/Model-9B-Q4_K_M.gguf"
    assert entries[0].size_gb == pytest.approx(7.1)  # the file plus the 1 GB headroom, counted once


def test_lfs_size_is_the_file_size_and_the_plain_size_is_the_fallback() -> None:
    assert parse_listing(listing(f("a.gguf", 3 * GB)), SRC)[0].size_gb == pytest.approx(4.0)
    assert parse_listing(listing(f("a.gguf", 3 * GB, lfs=False)), SRC)[0].size_gb == pytest.approx(4.0)


@pytest.mark.parametrize("needed,limits,tag", [
    (7.999, (8, 16), "fits now"), (8.0, (8, 16), "fits now"), (8.001, (8, 16), "fits later"),
    (16.0, (8, 16), "fits later"), (16.001, (8, 16), "too big"), (0.0, (8, 16), "fits now"),
])
def test_the_tag_boundaries_are_inclusive_at_the_limit(needed: float, limits: tuple[int, int], tag: str) -> None:
    assert fit_tag(needed, *limits) == tag


def test_headroom_decides_the_tag_and_is_added_once() -> None:
    src = {**SRC, "headroom_gb": 2.0}
    e = parse_listing(listing(f("a.gguf", 6 * GB), f("b.gguf", int(6.5 * GB))), src)
    assert (e[0].size_gb, e[0].title.endswith("fits now")) == (pytest.approx(8.0), True)  # 6 + 2 = 8 is still "fits now"
    assert e[1].title.endswith("fits later")


def test_split_shards_are_one_model_with_the_summed_size() -> None:
    shards = [f(f"Big-Q4-0000{i}-of-00003.gguf", 7 * GB) for i in (1, 2, 3)]
    e = parse_listing(listing(*shards, f("Small.gguf", GB)), SRC)
    assert [x.key for x in e] == ["Big-Q4.gguf", "Small.gguf"]
    assert e[0].title == "Big-Q4, 21.0 GB, too big"  # never "fits now" shard by shard


def test_an_incomplete_shard_set_is_left_out_not_guessed() -> None:
    e = parse_listing(listing(f("Big-00001-of-00003.gguf", 7 * GB), f("Big-00003-of-00003.gguf", 7 * GB), f("Small.gguf", GB)), SRC)
    assert [x.key for x in e] == ["Small.gguf"]


def test_two_quants_with_near_names_stay_two_entries() -> None:
    e = parse_listing(listing(f("M-Q4_K_M.gguf", 5 * GB), f("M-Q5_K_M.gguf", 6 * GB)), SRC)
    assert len(e) == 2 and e[0].key != e[1].key


@pytest.mark.parametrize("body", ["", "not json", "{}", '{"a": 1}', "null", "[1, 2]", "[[]]", '"x"'])
def test_a_body_that_is_not_a_file_list_is_no_data(body: str) -> None:
    with pytest.raises(NoData) as e:
        parse_listing(body, SRC)
    assert e.value.code in ("not_a_listing", "no_gguf")


def test_a_listing_without_a_gguf_file_is_no_data() -> None:
    with pytest.raises(NoData) as e:
        parse_listing(listing(f("README.md", 5, lfs=False), f("sub", 0, lfs=False, kind="directory")), SRC)
    assert e.value.code == "no_gguf"


@pytest.mark.parametrize("size", [0, -5, True, 1.5, "7", None, 10**14])
def test_a_file_with_a_bad_size_is_skipped_never_tagged(size: object) -> None:
    bad = {"type": "file", "path": "bad.gguf", "size": size}
    e = parse_listing(listing(bad, f("ok.gguf", GB)), SRC)
    assert [x.key for x in e] == ["ok.gguf"]


def test_names_are_cleaned_and_odd_entries_are_ignored() -> None:
    body = listing(f("nice‮\x00name.gguf", GB), {"type": "file"}, "str", f(123, 5), f("dir/inner.gguf", GB), f("x" * 400 + ".gguf", GB))  # type: ignore[arg-type]
    e = parse_listing(body, SRC)
    assert len(e) == 1 and "‮" not in e[0].title and "\x00" not in e[0].title


def test_a_huge_listing_is_capped() -> None:
    body = listing(*[f(f"m{i}.gguf", GB) for i in range(5000)])
    assert len(parse_listing(body, SRC)) <= 1000


def test_the_listing_url_is_the_api_path_of_the_repo() -> None:
    assert listing_url(SRC) == "https://huggingface.co/api/models/acme/Model-9B-GGUF/tree/main"


def test_defaults_are_one_gb_headroom_and_the_two_cards() -> None:
    assert SOURCE_DEFAULTS == {"headroom_gb": 1.0, "fits_now_gb": 8.0, "fits_later_gb": 16.0}
