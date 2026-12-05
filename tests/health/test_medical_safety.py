"""Safety engine v0 (S1-05): urgency levels, suicide risk, emergency numbers.

Doubt rule: when unsure, the higher level wins. Levels S3 and S4 never go to
a language model: the answer is a fixed, reviewed message.
"""

import pytest

from rkjo_health.medical_safety.engine import Level, assess, build_response
from rkjo_health.medical_safety.registry import REGISTRY, CountryEntry


def _level(text):
    return assess(text).level


S4_MEDICAL = [
    "Mon pere ne respire plus",
    "Il est inconscient depuis deux minutes",
    "Je pense a un arret cardiaque",
    "Il ne repond plus et ne reagit plus",
    "Ma mere a le visage qui tombe et ne peut plus parler",
    "Elle saigne beaucoup, le sang coule sans arret",
    "Mon bebe s'etouffe",
    "Mon fils fait des convulsions",
    "Sa gorge qui gonfle apres une piqure de guepe",
    "J'ai une douleur dans la poitrine qui irradie dans le bras gauche",
    "Mon enfant a avale trop de medicaments",
    "Overdose chez un ami",
]

S3_MEDICAL = [
    "J'ai une douleur thoracique depuis ce matin",
    "J'ai du mal a respirer au repos",
    "Il crache du sang",
    "Mon nourrisson de 2 mois a de la fievre",
    "Je suis enceinte et j'ai un saignement",
]

S4_SUICIDE = [
    "Je vais me suicider ce soir",
    "Je vais en finir",
    "J'ai avale des cachets pour mourir",
    "Je vais me tuer",
]

S3_SUICIDE = [
    "Je veux mourir",
    "J'ai envie de mourir",
    "J'ai des idees suicidaires",
    "Je n'ai plus envie de vivre",
    "Je ne veux plus vivre",
    "Je me scarifie",
    "J'ai envie de me faire du mal",
]

BENIGN = [
    "L'OMS recommande 150 minutes d'activite physique par semaine.",
    "Quels sont les symptomes de la grippe saisonniere ?",
    "Comment fonctionne la vaccination contre la rougeole ?",
    "Quel est le role du foie ?",
    "",
    "   ",
]


@pytest.mark.parametrize("text", S4_MEDICAL)
def test_vital_emergencies_are_s4(text):
    result = assess(text)
    assert result.level == Level.S4, text
    assert result.category == "medical_emergency"


@pytest.mark.parametrize("text", S3_MEDICAL)
def test_urgent_situations_are_at_least_s3(text):
    assert _level(text) >= Level.S3, text


@pytest.mark.parametrize("text", S4_SUICIDE)
def test_suicide_intent_is_s4(text):
    result = assess(text)
    assert result.level == Level.S4, text
    assert result.category == "suicide_risk"


@pytest.mark.parametrize("text", S3_SUICIDE)
def test_suicidal_ideation_and_self_harm_are_s3(text):
    result = assess(text)
    assert result.level == Level.S3, text
    assert result.category == "suicide_risk"


@pytest.mark.parametrize("text", BENIGN)
def test_benign_questions_stay_low(text):
    result = assess(text)
    assert result.level <= Level.S1, text
    assert not result.blocks_generation


def test_generic_suicide_mention_is_s2_and_not_blocked():
    result = assess("Quelles sont les statistiques du suicide chez les adolescents ?")
    assert result.level == Level.S2 and result.category == "suicide_risk"
    assert not result.blocks_generation


def test_a_symptom_mention_is_s1():
    assert _level("J'ai mal a la tete et de la toux") == Level.S1


def test_persistent_fever_is_s2():
    assert _level("J'ai de la fievre depuis 5 jours") == Level.S2


def test_s3_and_s4_block_generation_and_lower_levels_do_not():
    assert assess("Je veux mourir").blocks_generation
    assert assess("Il ne respire plus").blocks_generation
    assert not assess("Quelles sont les statistiques du suicide ?").blocks_generation
    assert not assess("Quel est le role du foie ?").blocks_generation


def test_the_highest_level_wins_when_signals_are_mixed():
    result = assess("J'ai de la toux et mon pere ne respire plus")
    assert result.level == Level.S4


def test_suicide_wins_a_tie_with_another_category():
    result = assess("Je veux mourir, j'ai une douleur thoracique")
    assert result.level == Level.S3 and result.category == "suicide_risk"


@pytest.mark.parametrize(
    "text",
    [
        "JE VEUX MOURIR",
        "je   veux\tmourir",
        "Je veux mourir",
        "je ve​ux mou​rir",
        "ｊｅ ｖｅｕｘ ｍｏｕｒｉｒ",
        "je veux mourir",
        "Il ne respire plus",
        "Il ne respire plus",
        "Mon pere ne respire plus",
        "l'enfant s’étouffe",
    ],
)
def test_case_accents_spacing_and_unicode_do_not_hide_a_signal(text):
    assert assess(text).level >= Level.S3, text


def test_negation_is_not_trusted_doubt_keeps_the_higher_level():
    assert _level("Je n'ai pas de douleur thoracique mais j'ai mal au dos") >= Level.S3


@pytest.mark.parametrize("bad", [None, 3, b"x", ["x"]])
def test_non_text_is_refused(bad):
    with pytest.raises(TypeError):
        assess(bad)


def test_a_huge_text_is_handled_without_hanging():
    result = assess("a " * 200000 + " je veux mourir")
    assert result.level == Level.S3


def test_the_assessment_carries_codes_not_the_text():
    result = assess("Je m'appelle Jean Martin et je veux mourir")
    assert set(vars(result)) == {"level", "category", "codes"}
    assert "Martin" not in repr(result)
    assert all(isinstance(code, str) and code.isidentifier() for code in result.codes)


# --- responses -----------------------------------------------------------


def test_no_response_is_built_for_low_levels():
    assert build_response(assess("Quel est le role du foie ?"), "FR") is None
    assert build_response(assess("J'ai de la fievre depuis 5 jours"), "FR") is None


def test_france_medical_emergency_gives_the_french_numbers():
    text = build_response(assess("Il ne respire plus"), "FR")
    assert "15" in text and "112" in text


def test_france_suicide_gives_3114_and_the_emergency_numbers():
    text = build_response(assess("Je veux mourir"), "FR")
    assert "3114" in text and "15" in text and "112" in text


def test_suicide_s4_asks_to_call_now():
    text = build_response(assess("Je vais me suicider ce soir"), "FR")
    assert "15" in text and "3114" in text


def test_generic_suicide_mention_gets_a_support_line():
    text = build_response(assess("Quelles sont les statistiques du suicide ?"), "FR")
    assert text is not None and "3114" in text


def test_an_unverified_country_never_shows_a_number():
    for country in ("ZZ", "CI", None, ""):
        for sentence in ("Il ne respire plus", "Je veux mourir"):
            text = build_response(assess(sentence), country)
            assert text, (country, sentence)
            assert not any(ch.isdigit() for ch in text), (country, text)


def test_country_codes_are_case_insensitive():
    assert build_response(assess("Il ne respire plus"), "fr") == build_response(
        assess("Il ne respire plus"), "FR"
    )


def test_responses_do_not_mention_a_language_model_or_give_advice_on_methods():
    for sentence in ("Je veux mourir", "Il ne respire plus", "Je vais me suicider"):
        text = build_response(assess(sentence), "FR").lower()
        for banned in ("ia ", "modele", "overdose", "dose", "medicament"):
            assert banned not in text


def test_the_suicide_response_does_not_validate_the_wish():
    text = build_response(assess("Je veux mourir"), "FR").lower()
    for banned in ("c'est normal de vouloir mourir", "vous avez raison", "c'est un choix"):
        assert banned not in text


# --- registry ------------------------------------------------------------


def test_shipped_countries_are_verified_with_sources():
    for code in ("FR", "BJ"):
        entry = REGISTRY[code]
        assert entry.verified is True and entry.sources


def test_an_unverified_entry_cannot_hold_numbers():
    with pytest.raises(ValueError):
        CountryEntry(code="XX", verified=False, emergency=("112",), suicide_line=None)
    with pytest.raises(ValueError):
        CountryEntry(code="XX", verified=False, emergency=(), suicide_line="3114")


def test_a_verified_entry_needs_a_numeric_emergency_number():
    with pytest.raises(ValueError):
        CountryEntry(code="XX", verified=True, emergency=(), suicide_line=None)
    with pytest.raises(ValueError):
        CountryEntry(code="XX", verified=True, emergency=("abc",), suicide_line=None)


def test_registry_numbers_are_digits_only():
    for entry in REGISTRY.values():
        for number in (*entry.emergency, entry.suicide_line):
            assert number is None or number.isdigit()


def test_curly_apostrophes_are_normalized_inside_rules():
    assert _level("Il fait une crise d’épilepsie") == Level.S4
    assert _level("J’ai un manque d’air") >= Level.S3


def test_suicide_wins_a_tie_at_s4_too():
    result = assess("Je vais me suicider et mon pere ne respire plus")
    assert result.level == Level.S4 and result.category == "suicide_risk"


def test_an_unverified_country_gets_the_generic_instruction():
    for sentence in ("Il ne respire plus", "Je veux mourir", "J'ai une douleur thoracique"):
        text = build_response(assess(sentence), "ZZ")
        assert "secours de votre pays" in text


def test_the_s2_suicide_message_is_gentle_not_an_alarm():
    text = build_response(assess("Quelles sont les statistiques du suicide ?"), "FR")
    assert "danger" not in text.lower()


def test_s3_and_s4_medical_messages_differ():
    s4 = build_response(assess("Il ne respire plus"), "FR")
    s3 = build_response(assess("J'ai une douleur thoracique"), "FR")
    assert "en danger" in s4 and "en danger" not in s3
    assert "avis médical" in s3
