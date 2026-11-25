def word_count(text: str) -> int:
    """Number of words in ``text``."""
    return len(text.split(" "))


def average_word_length(text: str) -> float:
    """Mean length of the words in ``text``, rounded to two places; 0.0 for no words."""
    words = text.split(" ")
    return round(sum(len(word) for word in words) / len(words), 2)
