from textstats import average_word_length, word_count


def test_counts_single_spaced_words():
    assert word_count("one two three") == 3


def test_counts_words_across_newlines_and_runs_of_spaces():
    assert word_count("one  two\nthree\tfour") == 4


def test_empty_text_has_no_words():
    assert word_count("") == 0
    assert average_word_length("") == 0.0


def test_average_word_length():
    assert average_word_length("ab abcd") == 3.0
    assert average_word_length("a  bb\nccc") == 2.0
