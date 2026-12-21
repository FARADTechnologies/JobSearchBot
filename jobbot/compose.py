from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Application letters.
#
# This first version is deterministic on purpose: the letter is assembled from
# the user's own profile text and the listing, with no model in the loop. A
# generated letter that misstates experience is worse than no application at
# all, and an employer who receives an obviously machine-written mail remembers
# the name. Per-vacancy tailoring is the next step and belongs behind a review
# gate, not in an unattended cron job.
# ---------------------------------------------------------------------------

AZ_LETTERS = "əğışöüçĞIİŞÖÜÇƏ"
CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def detect_language(text: str) -> str:
    """Return 'ru', 'az' or 'en' for the language the listing is written in."""
    sample = (text or "")[:1500]
    if not sample.strip():
        return "en"

    cyrillic_hits = len(CYRILLIC.findall(sample))
    if cyrillic_hits >= 12:
        return "ru"

    az_hits = sum(sample.count(ch) for ch in AZ_LETTERS)
    if az_hits >= 6:
        return "az"

    # Azerbaijani written without diacritics still uses these function words.
    az_words = re.findall(
        r"\b(?:vakansiya|namizəd|namizad|tələb|teleb|bilik|iş|is|üzrə|uzre|şirkət|sirket|təcrübə|tecrube|əmək|maaş)\b",
        sample.lower(),
    )
    if len(az_words) >= 3:
        return "az"
    return "en"


SUBJECTS = {
    "az": "{title} vakansiyası üzrə müraciət - {name}",
    "ru": "Отклик на вакансию «{title}» - {name}",
    "en": "Application for {title} - {name}",
}

GREETINGS = {
    "az": "Hörmətli {company} komandası,",
    "ru": "Уважаемая команда {company},",
    "en": "Dear {company} team,",
}

OPENINGS = {
    "az": "JobSearch.az saytında dərc olunmuş {title} vakansiyası ilə tanış oldum və bu vəzifəyə namizədliyimi təqdim etmək istəyirəm.",
    "ru": "Я ознакомился с вакансией «{title}», опубликованной на JobSearch.az, и хотел бы предложить свою кандидатуру.",
    "en": "I came across your {title} vacancy on JobSearch.az and would like to put myself forward for the role.",
}

BULLET_LEADS = {
    "az": "Qısaca özüm haqqında:",
    "ru": "Коротко о себе:",
    "en": "A short summary of my background:",
}

CLOSINGS = {
    "az": "CV-m məktuba əlavə olunub. Müsahibə üçün hər zaman əlçatanam və əlavə sənəd tələb olunarsa, məmnuniyyətlə təqdim edərəm.\n\nVaxtınız və diqqətiniz üçün təşəkkür edirəm.",
    "ru": "Моё резюме приложено к письму. Буду рад пройти собеседование и готов предоставить любые дополнительные документы.\n\nСпасибо за уделённое время.",
    "en": "My CV is attached. I am available for an interview at your convenience and happy to provide any further documents you need.\n\nThank you for your time and consideration.",
}

SIGNOFFS = {"az": "Hörmətlə,", "ru": "С уважением,", "en": "Kind regards,"}


def _contact_block(profile: dict) -> str:
    lines = [profile.get("full_name", "").strip()]
    for key in ("email", "phone", "location", "linkedin", "github"):
        value = (profile.get(key) or "").strip()
        if value:
            lines.append(value)
    return "\n".join(line for line in lines if line)


def _bullets(profile: dict, language: str) -> list[str]:
    highlights = profile.get("highlights") or {}
    if isinstance(highlights, dict):
        picked = highlights.get(language) or highlights.get("en") or []
    else:
        picked = highlights
    return [str(item).strip() for item in picked if str(item).strip()]


def compose_email(job: dict, profile: dict, language: str | None = None) -> tuple[str, str]:
    """Return (subject, body) for an application to one listing.

    `job` is a queue record; `profile` is the user's own profile document.
    """
    text = f"{job.get('title', '')} {job.get('job_description', '')}"
    language = language or detect_language(text)
    if language not in SUBJECTS:
        language = "en"

    name = (profile.get("full_name") or "").strip()
    title = (job.get("title") or "").strip()
    company = (job.get("company") or "").strip()

    subject = SUBJECTS[language].format(title=title, name=name).strip()

    parts = [
        GREETINGS[language].format(company=company or "Hiring"),
        "",
        OPENINGS[language].format(title=title),
    ]

    bullets = _bullets(profile, language)
    if bullets:
        parts += ["", BULLET_LEADS[language]]
        parts += [f"- {bullet}" for bullet in bullets]

    extra = (profile.get("closing_note") or {}).get(language) if isinstance(
        profile.get("closing_note"), dict
    ) else profile.get("closing_note")
    if extra:
        parts += ["", str(extra).strip()]

    parts += ["", CLOSINGS[language], "", SIGNOFFS[language], _contact_block(profile)]

    return subject, "\n".join(parts).strip()
