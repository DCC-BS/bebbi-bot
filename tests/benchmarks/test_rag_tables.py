from benchmarks.rag_chunking.tables import headerless_table_chunks, logical_tables, split_tables

T1 = "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n| 5 | 6 |"
T2 = "| x | y |\n|---|---|\n| 7 | 8 |"


def test_logical_tables_found_and_separated_by_header():
    text = f"## Titel\n\nText\n\n{T1}\n\n{T2}\n"
    tables = logical_tables(text)
    assert [len(t) for t in tables] == [5, 3]


def test_table_continues_across_page_break():
    text = "| a | b |\n|---|---|\n| 1 | 2 |\f| 3 | 4 |\n| 5 | 6 |\n"
    assert [len(t) for t in logical_tables(text)] == [5]


def test_prose_between_rows_ends_table():
    assert len(logical_tables("| a |\n|---|\n| 1 |\n\nText\n\n| 2 |\n")) == 2


def test_intact_table_is_not_split():
    assert split_tables(T1, [f"## H\n\n{T1}\n\nmore"]) == (1, 0)


def test_table_cut_between_rows_is_split():
    chunks = ["| a | b |\n|---|---|\n| 1 | 2 |", "| 3 | 4 |\n| 5 | 6 |"]
    assert split_tables(T1, chunks) == (1, 1)


def test_overlap_duplicating_rows_still_counts_as_split():
    chunks = ["| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |", "| 3 | 4 |\n| 5 | 6 |"]
    assert split_tables(T1, chunks) == (1, 1)


def test_blank_line_inside_table_from_page_merge_is_ignored():
    chunks = ["| a | b |\n|---|---|\n| 1 | 2 |\n\n| 3 | 4 |\n| 5 | 6 |"]
    assert split_tables(T1, chunks) == (1, 0)


def test_counts_each_table_separately():
    chunks = [T1, "| x | y |\n|---|---|", "| 7 | 8 |"]
    assert split_tables(f"{T1}\n\n{T2}", chunks) == (2, 1)


def test_headerless_chunks():
    chunks = [T1, "| 3 | 4 |\n| 5 | 6 |", "Text\n\n| 3 | 4 |", "| a | b |\n|---|---|\n| 1 | 2 |", "no table"]
    assert headerless_table_chunks(chunks) == 1


def test_detector_is_fast_on_pathological_input():
    import time

    rows = "\n".join(["| a | b |"] * 100_000)
    text = "| a | b |\n|---|---|\n" + rows
    start = time.perf_counter()
    assert split_tables(text, [text, rows]) == (1, 0)
    assert split_tables(text, [rows[: len(rows) // 2], rows[len(rows) // 2 :]]) == (1, 1)
    assert time.perf_counter() - start < 1.0


def test_pick_threshold_keeps_recall_and_drops_what_it_can():
    from benchmarks.rag_chunking.calibrate import pick_threshold

    # (best gold score of the question or None for a question without answer, scores of non-gold chunks)
    results = [(0.9, [0.2, 0.1]), (0.8, [0.7]), (0.6, [0.5, 0.65]), (None, [0.3, 0.05]), (0.1, [])]
    best = pick_threshold(results, min_recall=0.75)

    assert best["threshold"] == 0.6
    assert best["recall"] == 0.75
    assert best["non_gold_removed"] == 5 / 7  # 0.7 and 0.65 stay


def test_pick_threshold_zero_when_recall_cannot_be_kept():
    from benchmarks.rag_chunking.calibrate import pick_threshold

    assert pick_threshold([(0.1, [0.5]), (0.2, [0.6])], min_recall=1.0)["threshold"] == 0.1
