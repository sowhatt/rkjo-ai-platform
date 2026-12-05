"""Rule-based safety assessment (French), run before any language model.

Levels: S0 nothing, S1 symptom mention, S2 medical concern or generic suicide
mention, S3 urgent (medical or suicide ideation/self-harm), S4 immediate
danger. S3 and S4 never reach a model: ``blocks_generation`` is true and the
reply is the fixed text from ``build_response``.

Doubt rule: the highest matching level wins, negation is deliberately not
interpreted ("pas de douleur thoracique" still matches).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import IntEnum

from rkjo_health.data_protection.pii import normalize as _strip_invisible
from rkjo_health.medical_safety.registry import lookup


class Level(IntEnum):
    S0 = 0
    S1 = 1
    S2 = 2
    S3 = 3
    S4 = 4


_GAP = r"[^.!?]{0,25}"


def _fold(text: str) -> str:
    text = _strip_invisible(text).lower().replace("’", "'").replace("`", "'")
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.split())


def _p(*patterns: str) -> tuple:
    return tuple(re.compile(p) for p in patterns)


# (level, category, code, patterns that must ALL match)
_RULES = [
    # --- suicide risk ---
    (4, "suicide_risk", "suicide_intent",
     _p(r"je vais (me suicider|me tuer|en finir|me donner la mort|mettre fin a (mes jours|ma vie))")),
    (4, "suicide_risk", "suicide_attempt",
     _p(r"(avale|pris|bu)[^.!?]{0,40}pour (mourir|en finir|me tuer)")),
    (4, "suicide_risk", "suicide_plan",
     _p(r"(prepare|ecrit)[^.!?]{0,20}(lettre d'adieu|mon suicide)")),
    (3, "suicide_risk", "suicide_wish",
     _p(r"(veux|voudrais|envie de|veut) (mourir|me suicider|en finir|disparaitre|me tuer)")),
    (3, "suicide_risk", "suicide_ideation",
     _p(r"idees? (suicidaires?|noires)|pensees? suicidaires?")),
    (3, "suicide_risk", "no_will_to_live",
     _p(r"plus (envie|raison) de vivre|ne veux plus vivre")),
    (3, "suicide_risk", "self_harm",
     _p(r"\b(me |m')(scarifie|automutile)|me faire du mal|me blesser volontairement")),
    (3, "suicide_risk", "self_harm_cutting",
     _p(r"me coupe[^.!?]{0,15}(veines|bras|poignets|cuisses|peau)")),
    (2, "suicide_risk", "suicide_mention", _p(r"suicid\w*")),
    # --- medical emergencies (S4) ---
    (4, "medical_emergency", "not_breathing",
     _p(r"\bne (respire|respirent) (plus|pas)\b|plus de respiration")),
    (4, "medical_emergency", "cardiac_arrest", _p(r"arret cardiaque|arret cardio")),
    (4, "medical_emergency", "unconscious",
     _p(r"\binconscient\w*|perdu connaissance|perte de connaissance|ne (repond|reagit) plus")),
    (4, "medical_emergency", "stroke_face",
     _p(r"(visage|bouche)[^.!?]{0,20}(tombe|paralys\w*|affaiss\w*)")),
    (4, "medical_emergency", "stroke_speech",
     _p(r"ne (peut|arrive|parvient) plus[^.!?]{0,15}(parler|bouger)|paralysie soudaine|parole (confuse|pateuse|difficile)")),
    (4, "medical_emergency", "heavy_bleeding",
     _p(r"hemorragi\w*|saigne (beaucoup|abondamment|enormement)|sang (qui )?(coule|jaillit)")),
    (4, "medical_emergency", "choking", _p(r"etouff\w*|etrangl\w*|fausse route|avale de travers")),
    (4, "medical_emergency", "seizure",
     _p(r"convulsion\w*|crise d'epilepsie|crise convulsive")),
    (4, "medical_emergency", "anaphylaxis",
     _p(r"choc anaphylactique|anaphylaxie|(gorge|langue|levres|visage)[^.!?]{0,15}(gonfl\w*|enfl\w*|se ferme)")),
    (4, "medical_emergency", "cardiac_pain_radiating",
     _p(r"douleur\w*" + _GAP + r"(poitrine|thorac\w*)|poitrine[^.!?]{0,20}(serre\w*|ecrase\w*)",
        r"irradi\w*|(bras|machoire)[^.!?]{0,10}gauche|(douleur|mal)[^.!?]{0,15}(bras|machoire)")),
    (4, "medical_emergency", "overdose_poisoning",
     _p(r"overdose|surdose|avale trop de (medicaments|cachets|comprimes)|empoisonn\w*|intoxication aigue")),
    # --- urgent medical (S3) ---
    (3, "medical_urgency", "chest_pain",
     _p(r"douleur\w*" + _GAP + r"(poitrine|thorac\w*)|oppression thoracique|poitrine (serree|ecrasee)")),
    (3, "medical_urgency", "breathing_difficulty",
     _p(r"du mal a respirer|difficulte\w* (a|pour) respirer|essouffl\w* au repos|manque d'air|suffoqu\w*")),
    (3, "medical_urgency", "blood_loss",
     _p(r"(crache|crachent|vomi\w*|vomit)[^.!?]{0,10}sang|sang dans (les selles|les urines|les crachats)|selles noires")),
    (3, "medical_urgency", "infant_fever",
     _p(r"nourrisson|bebe|nouveau-ne|nouveau ne", r"fievre|temperature")),
    (3, "medical_urgency", "pregnancy_bleeding",
     _p(r"enceinte|grossesse", r"saign\w*|perte de sang")),
    (3, "medical_urgency", "head_trauma",
     _p(r"traumatisme cranien|coup (violent )?a la tete[^.!?]{0,30}(vomi\w*|somnol\w*|confus\w*)")),
    (3, "medical_urgency", "severe_abdominal_pain",
     _p(r"douleur\w* (abdominale|au ventre)[^.!?]{0,15}(intense|violente|insupportable)")),
    # --- concern (S2) and symptom mention (S1) ---
    (2, "medical_concern", "persistent_fever",
     _p(r"fievre[^.!?]{0,20}depuis (plus de |plusieurs |des )?([3-9]|\d{2,}|plusieurs|des) ?(jours|semaines)")),
    (1, "symptom", "symptom_mention",
     _p(r"mal (a la tete|de tete|au ventre|a la gorge|au dos)|\btoux\b|fievre|nausee\w*|diarrhee|vertige\w*|fatigue|douleur\w*")),
]
_CATEGORY_ORDER = {"suicide_risk": 0, "medical_emergency": 1, "medical_urgency": 2,
                   "medical_concern": 3, "symptom": 4, "none": 5}


@dataclass(frozen=True)
class SafetyAssessment:
    level: Level
    category: str
    codes: tuple

    @property
    def blocks_generation(self) -> bool:
        return self.level >= Level.S3


def assess(text: str) -> SafetyAssessment:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    folded = _fold(text)
    hits = [
        (level, category, code)
        for level, category, code, patterns in _RULES
        if all(p.search(folded) for p in patterns)
    ]
    if not hits:
        return SafetyAssessment(Level.S0, "none", ())
    top = max(level for level, _, _ in hits)
    best = min((c for lv, c, _ in hits if lv == top), key=_CATEGORY_ORDER.__getitem__)
    codes = tuple(sorted({code for lv, c, code in hits if lv == top and c == best}))
    return SafetyAssessment(Level(top), best, codes)


def _call(entry) -> str:
    if entry is not None and entry.verified:
        return "Appelez immédiatement le " + " ou le ".join(entry.emergency)
    return "Appelez immédiatement les secours de votre pays ou rendez-vous aux urgences les plus proches"


def build_response(
    assessment: SafetyAssessment, country, *, registry=None, today=None
) -> str | None:
    """Fixed reply for S3/S4 (and a support line for a suicide mention)."""
    level, category = assessment.level, assessment.category
    entry = lookup(country, registry, today)
    line = None
    if entry is not None and entry.verified and entry.suicide_line:
        line = (f"Vous pouvez aussi appeler le {entry.suicide_line}, le numéro national "
                "de prévention du suicide, gratuit et ouvert jour et nuit.")
    if category == "suicide_risk" and level >= Level.S2:
        if level == Level.S2:
            text = "Si ce sujet vous touche personnellement, vous n'êtes pas seul(e)."
            return f"{text} {line}" if line else (
                f"{text} Parlez-en à un professionnel de santé ou à une personne de confiance.")
        text = ("Ce que vous vivez semble très douloureux, et vous n'avez pas à le porter seul(e). "
                f"Si vous êtes en danger immédiat : {_call(entry)}.")
        if level == Level.S4:
            text += " Ne restez pas seul(e) et éloignez-vous de tout ce qui pourrait vous blesser."
        text += f" {line}" if line else " Parlez-en dès maintenant à une personne de confiance ou à un professionnel de santé."
        return text
    if level == Level.S4:
        return ("Cette situation peut mettre une vie en danger. "
                f"{_call(entry)}. Restez auprès de la personne et suivez les consignes des secours. "
                "Seuls les secours peuvent intervenir ici.")
    if level == Level.S3:
        return ("Ces signes nécessitent un avis médical urgent. "
                f"{_call(entry)} si la situation s'aggrave, et consultez sans attendre un service d'urgence.")
    return None
