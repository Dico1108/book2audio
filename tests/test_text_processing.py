from book2audio.chapters import split_chapters, word_count
from book2audio.chunking import chunk_units, ends_sentence
from book2audio.cleanup_basic import clean
from book2audio.cleanup_claude import Job, review_notes
from book2audio.pronunciations import apply_pronunciations, load_pronunciations


def test_chunks_never_split_a_sentence():
    units = [f"Sentence number {i} ends here." for i in range(200)]
    chunks = chunk_units(units, max_chars=300)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk) <= 300 + 60  # small allowance for one unit
        assert ends_sentence(chunk)


def test_chunks_carry_unfinished_units_forward():
    units = ["Opening line.", "This sentence has no end", "and continues here.", "Final."]
    chunks = chunk_units(units, max_chars=45)
    joined = "\n\n".join(chunks)
    assert "This sentence has no end\n\nand continues here." in joined


def test_oversize_unit_is_split_at_sentences():
    big = " ".join(f"Word{i} is here." for i in range(500))
    chunks = chunk_units([big], max_chars=400)
    assert all(len(c) <= 400 for c in chunks)
    assert len(chunks) > 1


def test_split_chapters_from_markers():
    text = "Front text.\n<<<CHAPTER: One>>>\nFirst body.\n<<<CHAPTER: Two>>>\nSecond body."
    chapters = split_chapters(text, "Book")
    assert [c.title for c in chapters] == ["Front matter", "One", "Two"]
    assert chapters[1].text == "First body."


def test_split_chapters_without_markers_is_one_chapter():
    chapters = split_chapters("Just text.", "My Book")
    assert [c.title for c in chapters] == ["My Book"]


def test_basic_cleanup_rejoins_hyphens_and_removes_page_numbers_and_markers():
    raw = "The exam-\nple is good.\n\n42\n\nChapter 3\nThe story starts\nhere and goes on.[12] Then more."
    out = clean(raw)
    assert "example" in out
    assert "\n42\n" not in out
    assert "<<<CHAPTER: Chapter 3>>>" in out
    assert "here and goes on. Then more." in out or "here and goes on Then more." in out


def test_basic_cleanup_only_marks_real_headings():
    raw = (
        "power to change out of recognition and\n"
        "yet remain the same.\n"
        "Part II: Shopkeepers at War\n"
        "1\n"
        "I began this book.\n\n"
        "the story was that part in imperial administration. And what was true of the\n"
        "lower classes was also true of the rest of the empire, as far as anyone could tell.\n"
        "Part of the empire is gone.\n"
    )
    out = clean(raw)
    assert "<<<CHAPTER: Part II: Shopkeepers at War>>>" in out
    assert "<<<CHAPTER: part" not in out
    assert "<<<CHAPTER: Part of the empire" not in out
    assert "I began this book." in out  # uppercase I is a word, not a page number


def test_basic_cleanup_fixes_ligatures():
    assert clean("the ﬁrst ﬂoor") == "the first floor"


def test_word_count_change_is_flagged():
    raw = " ".join(["word"] * 100)
    job = Job(index=1, key="k", raw_text=raw, build_content=lambda: "", input_tokens=1, output_tokens=1)
    assert review_notes([job], [" ".join(["word"] * 100)]) == []
    notes = review_notes([job], [" ".join(["word"] * 90)])
    assert len(notes) == 1 and "Chunk 1" in notes[0]


def test_word_count_ignores_chapter_markers():
    assert word_count("<<<CHAPTER: Long Title Here>>>\nfour words in body") == 4


def test_pronunciations(tmp_path):
    f = tmp_path / "pronunciations.txt"
    f.write_text("# comment\nHermione = Her-my-oh-nee\nNyx = nicks\n", encoding="utf-8")
    rules = load_pronunciations(f)
    out = apply_pronunciations("hermione met Nyx, not Nyxia.", rules)
    assert out == "Her-my-oh-nee met nicks, not Nyxia."
