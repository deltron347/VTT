"""Word error rate and word-level diff helpers (pure, no I/O)."""

import difflib
import re

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


def normalize(text: str) -> list[str]:
    """Lowercase and split into words, dropping punctuation (keeps inner apostrophes)."""
    return _WORD.findall(text.replace("\u2019", "'").lower())


def _edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, wa in enumerate(a, start=1):
        cur = [i]
        for j, wb in enumerate(b, start=1):
            cost = 0 if wa == wb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def wer(ref: str, hyp: str) -> float:
    """Word error rate: word-level Levenshtein distance divided by reference length."""
    r = normalize(ref)
    h = normalize(hyp)
    if not r:
        return 0.0 if not h else 1.0
    return _edit_distance(r, h) / len(r)


def diff_words(ref: str, hyp: str) -> list[tuple[str, str]]:
    """Align hypothesis to reference; return (word, tag) pairs for display.

    Tags: "equal", "replace", "insert" (hyp word with no ref counterpart),
    "delete" (ref word missing from hyp; included with the ref word).
    """
    r = normalize(ref)
    h = normalize(hyp)
    out: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(None, r, h, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            out.extend((w, "equal") for w in h[j1:j2])
        elif op == "insert":
            out.extend((w, "insert") for w in h[j1:j2])
        elif op == "delete":
            out.extend((w, "delete") for w in r[i1:i2])
        else:  # replace
            ref_span = r[i1:i2]
            hyp_span = h[j1:j2]
            n = min(len(ref_span), len(hyp_span))
            out.extend((w, "replace") for w in hyp_span[:n])
            out.extend((w, "insert") for w in hyp_span[n:])
            out.extend((w, "delete") for w in ref_span[n:])
    return out
