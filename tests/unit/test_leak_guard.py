from core.guardrails import MAX_WORDS, find_problems

GIVEAWAYS = ["lock", "jitter", "single flight"]


def test_a_good_question_passes():
    assert find_problems("How many of those requests really need to run?", GIVEAWAYS, "") == []


def test_a_giveaway_word_is_caught():
    problems = find_problems("Could a lock help here?", GIVEAWAYS, "")

    assert problems == ["uses words that give the answer away: lock"]


def test_a_word_the_candidate_already_said_is_allowed():
    assert find_problems("Where would you put the lock?", GIVEAWAYS, "I'd use a lock.") == []


def test_giveaways_match_whole_words_and_any_case():
    assert find_problems("What about the block size?", GIVEAWAYS, "") == []
    assert find_problems("What about Single Flight?", GIVEAWAYS, "")


def test_two_questions_at_once_are_caught():
    assert find_problems("Why? And how?", GIVEAWAYS, "") == ["asks more than one question"]


def test_a_long_reply_is_caught():
    long_reply = "word " * MAX_WORDS + "end?"

    assert find_problems(long_reply, GIVEAWAYS, "") == [f"longer than {MAX_WORDS} words"]
