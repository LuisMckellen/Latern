"""The digest's pure parts: the one-sentence picker (at its length edge), the groups, the 7-local-day window, Eule's answer reduced to title and cite, the
asking loop on a fake clock."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from kit.digest_kit import lookup_of
from kit.sched_kit import pin_tz

from lantern.digest import MAX_SENTENCE, Paper, ask_eule, group_of, pick_sentence, query_of, week_window
from lantern.eule import MAX_ROWS, EuleError, rows_of


# ---- the sentence
def test_the_cue_sentence_wins_over_an_earlier_plain_one() -> None:
    text = "Ranking needs many labels. We propose a label model that needs no gold labels. It is fast."
    assert pick_sentence(text) == "We propose a label model that needs no gold labels."


def test_with_no_cue_the_first_real_sentence_is_taken() -> None:
    assert pick_sentence("Short one. Kernels for long sequences, nothing else. Another real sentence here.") == "Kernels for long sequences, nothing else."


@pytest.mark.parametrize("length,cut", [(MAX_SENTENCE - 1, False), (MAX_SENTENCE, False), (MAX_SENTENCE + 1, True)])
def test_a_sentence_is_cut_only_above_the_limit(length: int, cut: bool) -> None:
    sentence = ("word " * 100)[: length - 1] + "."
    assert len(sentence) == length
    got = pick_sentence(sentence)
    assert (got == sentence) is (not cut)
    assert len(got) <= MAX_SENTENCE and got.endswith("…") is cut


def test_a_sentence_is_copied_as_written_not_reworded() -> None:
    got = pick_sentence("We show that   prompt injection\nworks against most tested agents.")
    assert got == "We show that prompt injection works against most tested agents."  # only white space is flattened


@pytest.mark.parametrize("excerpt", ["", "   ", None, "Too short. Also short.", "...", 12345])
def test_no_usable_sentence_gives_an_empty_string(excerpt: object) -> None:
    assert pick_sentence(excerpt) == ""


def test_a_stored_text_cut_at_its_limit_ends_in_an_ellipsis_when_the_last_piece_has_no_full_stop() -> None:
    text = "First real sentence about the work. Second part that stops half way through the"
    assert pick_sentence(text, cut=True) == "First real sentence about the work."  # the first piece is whole: no ellipsis
    assert pick_sentence("Second part that stops half way through the", cut=True) == "Second part that stops half way through the…"
    assert pick_sentence("Second part that stops half way through the", cut=False) == "Second part that stops half way through the"


def test_an_injected_marker_or_link_in_the_abstract_cannot_reach_the_line() -> None:
    got = pick_sentence("We show [ev:999] that [click](https://evil.example/x) works well here.")
    assert "[ev:" not in got and "](" not in got


# ---- the groups
@pytest.mark.parametrize("title,text,group", [
    ("Weak Supervision for Ranking", "A label model.", "ML"),
    ("Prompt Injection Defences", "Agents read pages.", "Security"),
    ("A Study", "We find a backdoor in the training set.", "Security"),
    ("Causal Inference with Minimax Estimators", "A bound.", "Maths"),
    ("A Minimax Bound for Poisoning Attacks", "x", "Security"),  # both lists match: security first
    ("Insecure Code", "x", "ML"),  # "secur" is a word start: "Insecure" does not start with it
    ("Nothing in particular", "", "ML"),
])
def test_the_group_comes_from_fixed_word_lists_security_first(title: str, text: str, group: str) -> None:
    assert group_of(title, text) == group


# ---- the window
def test_the_window_is_seven_local_days_from_midnight() -> None:
    with pin_tz("UTC"):
        start, end = week_window(datetime(2031, 1, 9, 12, 0, tzinfo=UTC))
    assert start == datetime(2031, 1, 3, 0, 0, tzinfo=UTC) and end == datetime(2031, 1, 9, 12, 0, tzinfo=UTC)


def test_the_window_follows_the_local_day_across_a_clock_change() -> None:
    with pin_tz("Europe/Berlin"):  # the clocks go back on 2031-10-26: that week has a 25-hour day
        start, end = week_window(datetime(2031, 10, 29, 12, 0, tzinfo=UTC))
    assert start == datetime(2031, 10, 22, 22, 0, tzinfo=UTC)  # 23 Oct 00:00 local, still summer time (UTC+2)
    assert end - start > timedelta(days=6)


def test_the_window_in_a_zone_ahead_of_utc_starts_on_the_local_midnight() -> None:
    with pin_tz("Asia/Tokyo"):
        start, _ = week_window(datetime(2031, 1, 9, 20, 0, tzinfo=UTC))  # already 10 Jan, 05:00 in Tokyo
    assert start == datetime(2031, 1, 3, 15, 0, tzinfo=UTC)  # 4 Jan 00:00 Tokyo


# ---- Eule's answer
def body(**doc: object) -> bytes:
    return json.dumps(doc).encode()


def test_only_title_and_cite_are_read_from_an_answer() -> None:
    answer = body(rows=[{"title": "Notes on labels", "cite": "n1", "facts": ["secret thing"], "text": "pasted private text", "more": "x"}],
                  facts=["top-level fact"], text="top text")
    assert rows_of(answer) == [("Notes on labels", "n1")]
    assert "secret" not in repr(rows_of(answer)) and "pasted" not in repr(rows_of(answer))


def test_a_row_without_a_text_title_is_skipped_and_a_missing_cite_is_empty() -> None:
    assert rows_of(body(rows=[{"title": 5}, "x", None, {"cite": "c"}, {"title": "ok"}])) == [("ok", "")]


def test_no_rows_key_is_no_rows() -> None:
    assert rows_of(body()) == []


def test_at_most_max_rows_are_read() -> None:
    assert len(rows_of(body(rows=[{"title": f"t{i}"} for i in range(MAX_ROWS + 5)]))) == MAX_ROWS


@pytest.mark.parametrize("raw,why", [
    (b"not json", "not JSON"),
    (b"\xff\xfe", "not JSON"),
    (b"[1, 2]", "unexpected shape"),
    (b'"text"', "unexpected shape"),
    (b'{"rows": "x"}', "unexpected shape"),
    (b"[" * 100000, "not JSON"),  # nesting deep enough to overflow the parser
])
def test_an_odd_answer_is_an_error_with_a_short_reason(raw: bytes, why: str) -> None:
    with pytest.raises(EuleError, match=why):
        rows_of(raw)


# ---- the asking loop
class Clock:
    def __init__(self, step: float = 0.0) -> None:
        self.t, self.step = 0.0, step

    def __call__(self) -> float:
        now = self.t
        self.t += self.step
        return now


def paper(i: int, title: str | None = None) -> Paper:
    return Paper(i, 100 + i, "paper-radar", title if title is not None else f"Paper {i}", f"https://arxiv.org/abs/{i}", "", "ML")


def test_no_papers_means_nothing_to_check_and_eule_is_not_asked() -> None:
    calls: list = []
    found, line = ask_eule([], lookup_of(calls=calls), Clock(), 3.0, 20)
    assert (found, line) == ({}, "Eule: nothing to check (no papers this week)") and calls == []


def test_no_lookup_says_not_connected() -> None:
    assert ask_eule([paper(1)], None, Clock(), 3.0, 20) == ({}, "Eule: not checked (not connected)")


def test_every_paper_is_asked_once_and_the_notes_land_on_their_paper() -> None:
    calls: list = []
    found, line = ask_eule([paper(1), paper(2)], lookup_of([("A note", "n:1")], calls=calls), Clock(), 3.0, 20)
    assert line == "Eule: checked 2 of 2 papers" and found == {1: ["A note (n:1)"], 2: ["A note (n:1)"]}
    assert [q for q, _ in calls] == ["Paper 1", "Paper 2"]


def test_the_time_handed_to_each_question_is_what_is_left_of_one_budget() -> None:
    calls: list = []
    ask_eule([paper(1), paper(2), paper(3)], lookup_of(calls=calls), Clock(step=1.0), 3.0, 20)
    # the clock reads: start 0, then 1 before the first question, 2 before the second, 3 before the third (no time left)
    assert [round(left, 1) for _, left in calls] == [2.0, 1.0]


def test_a_budget_that_runs_out_stops_the_asking_and_says_so() -> None:
    found, line = ask_eule([paper(1), paper(2), paper(3)], lookup_of([("N", "c")]), Clock(step=1.0), 3.0, 20)
    assert line == "Eule: checked 2 of 3 papers (out of time)" and set(found) == {1, 2}


def test_a_failure_on_the_first_question_means_not_checked_with_the_reason() -> None:
    calls: list = []
    found, line = ask_eule([paper(1), paper(2)], lookup_of(fail="not running", calls=calls), Clock(), 3.0, 20)
    assert (found, line) == ({}, "Eule: not checked (not running)") and len(calls) == 1  # one failure ends the asking: the 3 s are not spent twice


def test_a_failure_part_way_keeps_what_was_found() -> None:
    answers = iter([[("N", "c")], EuleError("did not answer in time")])

    def lookup(query: str, left: float):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    found, line = ask_eule([paper(1), paper(2), paper(3)], lookup, Clock(), 3.0, 20)
    assert line == "Eule: checked 1 of 3 papers (did not answer in time)" and found == {1: ["N (c)"]}


def test_at_most_max_asks_are_asked_and_the_line_says_so() -> None:
    calls: list = []
    _, line = ask_eule([paper(i) for i in range(5)], lookup_of(calls=calls), Clock(), 3.0, 2)
    assert len(calls) == 2 and line == "Eule: checked 2 of 5 papers (at most 2 are asked)"


def test_a_reason_is_flattened_and_cut() -> None:
    _, line = ask_eule([paper(1)], lookup_of(fail="line one\nline two [ev:7] " + "x" * 200), Clock(), 3.0, 20)
    assert "\n" not in line and "[ev:" not in line and len(line) < 130


def test_what_eule_sends_back_is_flattened_and_cannot_carry_a_marker_or_a_link() -> None:
    rows = [("Notes [ev:42] on\nlabels [x](http://evil.example)", "cite [ev:9]"), ("", "empty title"), ("Second", ""), ("Third", "")]
    found, _ = ask_eule([paper(1)], lookup_of(rows), Clock(), 3.0, 20)
    text = " ".join(found[1])
    assert "[ev:" not in text and "](" not in text and "\n" not in text
    assert len(found[1]) == 2  # at most two notes per paper, and a row with no title is not one of them


def test_a_title_with_nothing_in_it_is_not_sent_to_eule() -> None:
    calls: list = []
    ask_eule([paper(1, title="   ")], lookup_of(calls=calls), Clock(), 3.0, 20)
    assert calls == []


def test_the_question_is_the_cleaned_title_cut_to_200() -> None:
    assert query_of("A  title\nwith [ev:3] marks " + "y" * 500).count("\n") == 0
    assert len(query_of("z" * 500)) == 200
    assert "[ev:" not in query_of("a [ev:3] b")


def test_a_moment_in_utc_is_what_the_window_returns() -> None:
    _, end = week_window(datetime(2031, 1, 9, 12, 0, tzinfo=UTC))
    assert end.tzinfo is not None and end.utcoffset() == timedelta(0)
