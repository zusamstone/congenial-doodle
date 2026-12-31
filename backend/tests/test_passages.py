import attachments
import passages
from passages import File

FILLER = "The weather was mild and the walls were painted again. " * 40
BOOK = (
    "The House\nA story.\n\n" + FILLER * 5 + "\n\nAnna hid the silver keys under the oak.\n\n"
    + FILLER * 5 + "\n\nThe gardener left in March, because of the well.\n\n" + FILLER * 5
)


def test_finds_what_the_question_is_about() -> None:
    found = passages.find([File("book.txt", BOOK)], ["Where is the silver key?"], 600)
    assert "under the oak" in found and "gardener" not in found
    assert 'name="book.txt"' in found and len(found) < 600 * 4 + 200
    follow_up = passages.find(
        [File("book.txt", BOOK)], ["When did the gardener leave?", "And why?"], 600
    )
    assert "because of the well" in follow_up


def test_a_question_about_everything_gets_parts_from_all_over() -> None:
    text = "\n\n".join(f"Chapter{number} " + "x " * 420 for number in range(60))
    found = passages.find([File("a", text)], ["Summarize it"], 2000)
    assert "Chapter0 " in found and any(f"Chapter{n} " in found for n in range(45, 60))
    assert "[...]" in found and attachments.about_tokens(found) < 2200
    assert passages.find([File("a", text, old=True)], ["Thanks!"], 2000) == ""


def test_only_files_that_do_not_fit_are_searched() -> None:
    small, big = File("small", "x" * 400), File("big", "x" * 40_000)
    assert passages.choose_whole([small, big], 100_000) == {0, 1}
    assert passages.choose_whole([small, big], 4000) == {0}
    assert passages.choose_whole([File("old", "x", old=True)], 4000) == set()


def test_other_alphabets_take_more_room() -> None:
    assert attachments.about_tokens("豆" * 300) > 2 * attachments.about_tokens("b" * 300)


def test_ranks_frequent_topic_words_above_fifty_percent_df() -> None:
    sections = [
        f"Section {i}: this lease mentions rent once. " + "notes " * 140
        for i in range(6)
    ]
    sections[3] = "Section 3: rent rent rent rent rent due on the first! " + "notes " * 140
    # 4 more plain sections so "rent" appears in 6/10 = 60% of chunks (> 50% cliff)
    for i in range(6, 10):
        sections.append(f"Section {i}: quiet appendix. " + "notes " * 140)
    doc = "\n\n".join(sections)
    found = passages.find([File("lease.txt", doc)], ["What does this say about rent?"], 350)
    assert "due on the first" in found
    summary = passages.find([File("lease.txt", doc)], ["Summarize this"], 700)
    assert "Section 0:" in summary and "[...]" in summary
