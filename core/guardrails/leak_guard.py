"""Checks each interviewer question before the candidate sees it.

The interviewer must not hand over the answer. It never gets the full marking scheme, and
this check catches the rest: a giveaway word the candidate hasn't said yet, a reply that
asks several things at once, or one that runs on.
"""

import re

MAX_WORDS = 60


def contains_term(text: str, term: str) -> bool:
    """Whole-word match, ignoring case, so "TTL" doesn't match inside "subtitle"."""
    return re.search(rf"(?<!\w){re.escape(term.strip())}(?!\w)", text, re.IGNORECASE) is not None


def find_problems(question: str, giveaways: list[str], already_said: str) -> list[str]:
    """Return what is wrong with the question, or an empty list if it may be shown.

    `already_said` is everything the candidate and the main question have said so far.
    A giveaway word in it is no longer a secret, so it is allowed.
    """
    problems = []
    if len(question.split()) > MAX_WORDS:
        problems.append(f"longer than {MAX_WORDS} words")
    if question.count("?") > 1:
        problems.append("asks more than one question")
    revealed = [
        term
        for term in giveaways
        if term.strip() and contains_term(question, term) and not contains_term(already_said, term)
    ]
    if revealed:
        problems.append("uses words that give the answer away: " + ", ".join(revealed))
    return problems
