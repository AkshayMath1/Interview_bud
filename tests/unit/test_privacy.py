"""Personal details are removed before a model reads a file (core/privacy.py)."""

from core.privacy import clean

RESUME = """Meera Kulkarni
meera.kulkarni@example.com · +91 555 012 3456 · linkedin.com/in/meera-example
https://github.com/meera-example
Senior Software Engineer (2022 – 2025), 2019-2021 at Brightcart.
Cut p95 latency from 900 ms to 300 ms. Kulkarni led the rewrite."""


def test_contact_details_and_the_name_are_replaced():
    cleaned = clean(RESUME, "resume", "Meera Kulkarni")

    for gone in ("example.com", "555", "linkedin", "github", "Meera", "Kulkarni"):
        assert gone not in cleaned.text
    assert cleaned.text.startswith("[name]\n[email] · [phone] · [link]\n[link]")
    assert cleaned.removed == {"email": 1, "link": 2, "phone": 1, "name": 2}


def test_years_and_measurements_stay():
    cleaned = clean(RESUME, "resume", "Meera Kulkarni")

    assert "(2022 – 2025)" in cleaned.text and "2019-2021" in cleaned.text
    assert "900 ms to 300 ms" in cleaned.text


def test_phone_numbers_in_other_shapes():
    for phone in ("(555) 201-7788", "+1 555 0100 222", "555.201.7788", "+46 555 123 456"):
        assert clean(f"Call {phone} today", "jd").text == "Call [phone] today", phone


def test_a_name_is_found_in_any_letter_case():
    assert clean("MEERA KULKARNI, engineer", "resume", "Meera Kulkarni").text == "[name], engineer"


def test_a_short_part_of_a_name_is_left_alone():
    """Removing "Li" everywhere would break words such as "Linux"."""
    assert clean("Li Wei uses Linux", "resume", "Li Wei").text == "[name] uses Linux"


def test_documents_keep_their_links_but_lose_emails_and_the_name():
    text = "See https://docs.python.org/3/ or mail meera@example.com. Notes by Meera Kulkarni."
    cleaned = clean(text, "doc", "Meera Kulkarni")

    assert "https://docs.python.org/3/" in cleaned.text
    assert "[email]" in cleaned.text and "[name]" in cleaned.text


def test_without_a_name_only_the_patterns_are_removed():
    assert clean("Meera, meera@example.com", "resume").text == "Meera, [email]"
