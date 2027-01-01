"""Is a text in English? CVs and letters are written in English only for now, and the
checks on them read only English, so other text has to be noticed and said."""

import re
from functools import lru_cache

# Small words that are common in one language and rare in the others. Words that are also
# English, or parts of names ("die", "on", "de", "la"), are left out.
_SMALL_WORDS = [
    set(words.split())
    for words in (
        "und der das mit für von wir ist eine einen zu auf sie bei im sind oder ihre werden",
        "et les des une pour avec nous vous dans du est sur votre notre aux au",
        "y los las para con una por del que en su nuestro",
        "os uma não em para da dos seu",
        "il di della con che una nel gli sono",
        "het een van voor wij zijn bij op ons je",
        "och att för med som är av på",
        "og til på som av med er",
        "w z na oraz się jest dla",
    )
]
_ENGLISH = set(
    "the and of to for with you our your are will from this that by have".split()
)

POST_NOT_ENGLISH = (
    "This job post is not in English. We write CVs and letters in English only for now. "
    "Check that the employer accepts them."
)
CV_NOT_ENGLISH = (
    "Your CV is not in English. We write CVs and letters in English only for now. "
    "Check each line against your own CV."
)


@lru_cache(maxsize=256)
def looks_english(text: str) -> bool:
    """False only when another language is plain to see; a short or unclear text is English.
    ponytail: counts small words and accents of the common European languages, and other
    alphabets. One short line without either is taken for English.
    """
    words = re.findall(r"[^\W\d_]+", text or "")
    letters = "".join(words)
    if sum(ord(c) > 0x24F for c in letters) > len(letters) / 2:
        return False  # Cyrillic, Greek, Arabic, Chinese...
    # Names are left out: MIT is not "mit", and Zürich is in English texts too.
    low = [w for w in words if w.islower()]
    other = max(sum(w in small for w in low) for small in _SMALL_WORDS)
    if other:  # "café" alone says nothing
        other += sum(not w.isascii() for w in low)
    plain = other >= 3 or (other == 2 and len(words) <= 12)  # a line or two
    return not plain or other <= sum(w.lower() in _ENGLISH for w in words)
