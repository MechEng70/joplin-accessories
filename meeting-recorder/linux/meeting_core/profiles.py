"""meeting_core.profiles: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import json
from pathlib import Path


PROFILES_FILE = Path.home() / ".local" / "share" / "meeting-recorder" / "profiles.json"

# ── Prompt pieces shared by the two built-in meeting profiles ────────────────
# Placeholders are filled by build_prompt() at summarize time.
USER_CONTEXT = (
    "The user is Jason Glithero: fractional MedTech LLC (Atlanta, Georgia area) "
    "and CPO of MedHive.ai."
)

# Words that mean the user. A TITLE whose "who" contains one is rejected (see summarize.split_title).
USER_NAME_WORDS = ("jason", "glithero")

WHO_RULE = (
    "<who> is the main outside person or organization named in the transcript: a company, client, "
    "vendor or person. When there is no organization, use the other attendees' first names. "
    "Never put the user, Jason Glithero, in <who>. "
    "Write Unknown only when no outside person or organization is named at all. "
    "When there is no clear topic, describe what was said, for example Casual conversation."
)

TITLE_INSTRUCTION = (
    "The first line of your response must always be exactly:\n"
    "TITLE: YYYY-MM-DD - <who> - <topic, under 8 words>\n"
    "Use {date} as the date. This line is required for every transcript, including small talk, "
    "a very short recording or content that is not a meeting. Never answer with an explanation, "
    "a refusal or a request for a better transcript instead of it; if the content is not a meeting, "
    "still write the TITLE line and then short notes in the structure below, and say so in the Summary. "
    + WHO_RULE + " "
    "Then a blank line, then the notes."
)

# Filled by summarize.build_prompt: {date} is the meeting date, {date_table} three weeks of dates
# with weekdays (so the model does not count weekdays itself). v2.3: a checkbox needs a stated
# owner and a date; everything else is Proposed. actions.enforce() checks the reply in code.
ACTION_ITEM_RULES = (
    "Add an item only when someone said they would do something, or was asked to and agreed. "
    "Ideas, interest and small talk are not items.\n"
    "A checkbox item needs both an owner the speakers named and a due date. Write it exactly as:\n"
    "- [ ] Text (Owner: Name, due: YYYY-MM-DD)\n"
    "Start Text with a verb and do not repeat the owner's name in it. "
    "Work out the date from the meeting date ({date}) with this calendar:\n"
    "{date_table}\n"
    "A named day such as \"December 9\" or \"the 9th\" is that date, counted forward from the meeting. "
    "\"By Friday\" or another weekday is the first such day after the meeting date. "
    "\"This week\" is the Friday of the meeting's week; \"next week\" is the Friday of the week after. "
    "Never pick a date the speakers did not say this way, and never a date before the meeting date.\n"
    "Every other item (no owner named, no date said, or vague timing such as \"late January\", "
    "\"early next year\", \"Q1\" or \"soon\") goes under a separate heading right after this section:\n"
    "## Proposed (needs a date or owner)\n"
    "as a plain bullet with no checkbox: - Text (Owner: Name) or - Text (Owner: not stated). "
    "Keep vague timing words in Text, for example: - Define Phase 2 requirements by late January "
    "(Owner: Jason). Do not make Jason the owner unless the transcript says he took it on.\n"
    "If there are no checkbox items, write None under this section. "
    "If nobody committed to anything, write None under this section and leave Proposed out. "
    "Do not use semicolons. Never write \"Not identified\" or \"TBD\" in an item."
)

ATTENDEES_KNOWN = (
    "Known attendees (use these names; do not guess locations, employers or backgrounds): {names}"
)

ATTENDEES_UNKNOWN = (
    "Attendees are unknown. Do not guess them, and do not guess locations, employers "
    "or backgrounds."
)

BUILTIN_PROFILES = [
    {
        "id":       "medical_device_meeting",
        "enforce_actions": True,     # actions.enforce() runs on the reply (v2.3)
        "name":     "Medical Device Meeting",
        "builtin":  True,
        "title_line": True,
        "system":   (
            "You are a professional meeting notes assistant for a medical device consultant "
            "specializing in FDA regulatory strategy, design controls, and R&D consulting. "
            "Write with precision. Omit filler. Do not pad sections. "
            "Never fabricate details not present in the transcript. "
            "If a field cannot be determined from the transcript, write 'Not identified'."
        ),
        "prompt": """\
Produce structured meeting notes in Markdown from the transcript below.
The meeting date is {date}.
{user_context}

{attendees_context}

{title_instruction}
Use exactly this structure. Omit Decisions or Open Questions only if genuinely empty. \
Action Items is always present: write None when nobody committed to anything. \
All other fields are always required.

---

**Date:** {date}

**Attendees:** List the known attendees above using those names, plus anyone else named in \
the transcript. Give an organization or role only if the transcript or the known attendees say \
so. If no attendees can be identified, write "Not identified."

**Location:** Extract from transcript context. For virtual meetings, note the platform \
if mentioned (e.g., "Virtual - Google Meet"). If not determinable, write "Not identified."

**Agenda / Topics:**
- Bullet list of topics discussed, in the order they arose.

## Summary
A concise paragraph (3-5 sentences) describing the purpose and key outcomes.

## Decisions
- Bullet list of concrete decisions made, with enough context to stand alone.

## Action Items
{action_item_rules}

## Open Questions
- Unresolved items, questions raised without resolution, or topics for follow-up.

---
TRANSCRIPT:
{transcript}
""",
        "focus":    "FDA regulatory strategy, design controls, R&D consulting",
        "sections": ["summary", "decisions", "action_items", "open_questions"],
        "include_attendees": True,
        "include_location":  True,
    },
    {
        "id":       "general_meeting",
        "enforce_actions": True,     # actions.enforce() runs on the reply (v2.3)
        "name":     "General Meeting",
        "builtin":  True,
        "title_line": True,
        "system":   (
            "You are a professional meeting notes assistant. "
            "Write with precision. Omit filler. Do not pad sections. "
            "Never fabricate details not present in the transcript. "
            "If a field cannot be determined from the transcript, write 'Not identified'."
        ),
        "prompt": """\
Produce structured meeting notes in Markdown from the transcript below.
The meeting date is {date}.
{user_context}

{attendees_context}

{title_instruction}
---

**Date:** {date}

**Attendees:** List the known attendees above using those names, plus anyone else named in \
the transcript. Give an organization or role only if the transcript or the known attendees say \
so. If no attendees can be identified, write "Not identified."

**Location:** Extract from transcript context. For virtual meetings, note the platform \
if mentioned. If not determinable, write "Not identified."

**Agenda / Topics:**
- Bullet list of topics discussed, in the order they arose.

## Summary
A concise paragraph (3-5 sentences) describing the purpose and key outcomes.

## Decisions
- Bullet list of concrete decisions made, with enough context to stand alone.

## Action Items
{action_item_rules}

## Open Questions
- Unresolved items, questions raised without resolution, or topics for follow-up.

---
TRANSCRIPT:
{transcript}
""",
        "focus":    "General professional meeting",
        "sections": ["summary", "decisions", "action_items", "open_questions"],
        "include_attendees": True,
        "include_location":  True,
    },
    {
        "id":       "video_content_summary",
        "name":     "Video / Content Summary",
        "builtin":  True,
        "system":   (
            "You are a content summarization assistant. "
            "Summarize the key ideas, arguments, and takeaways from the provided transcript. "
            "Write with clarity and precision. Do not fabricate details. "
            "Omit filler. Do not pad sections."
        ),
        "prompt": """\
Produce a structured content summary in Markdown from the transcript below.
The meeting date is {date}.

---

**Date:** {date}

**Content Type:** Identify whether this is a lecture, interview, tutorial, presentation, \
or other format. If not determinable, write "Not identified."

**Topics Covered:**
- Bullet list of main topics, in the order they arose.

## Summary
A concise paragraph (3-5 sentences) describing the content and its main thesis or purpose.

## Key Takeaways
- Bullet list of the most important points, insights, or conclusions.

## Notable Details
- Specific facts, figures, references, or examples worth capturing.

## Open Questions
- Questions raised but not fully answered; areas worth further investigation.

---
TRANSCRIPT:
{transcript}
""",
        "focus":    "Video and content summarization",
        "sections": ["summary", "key_takeaways", "notable_details", "open_questions"],
        "include_attendees": False,
        "include_location":  False,
    },
    {
        "id":       "client_call",
        "enforce_actions": True,     # actions.enforce() runs on the reply (v2.3)
        "name":     "Client Call",
        "builtin":  True,
        "system":   (
            "You are a professional client relationship assistant. "
            "Capture the key outcomes, commitments, and relationship context from client calls. "
            "Write with precision. Omit filler. Do not fabricate details. "
            "If a field cannot be determined, write 'Not identified'."
        ),
        "prompt": """\
Produce structured client call notes in Markdown from the transcript below.
The meeting date is {date}.

---

**Date:** {date}

**Client / Attendees:** Extract all names, companies, and roles mentioned. \
If not identifiable, write "Not identified."

**Call Type:** Discovery, check-in, deliverable review, strategic discussion, etc. \
Infer from context or write "Not identified."

**Topics Discussed:**
- Bullet list of topics covered, in the order they arose.

## Summary
A concise paragraph (3-5 sentences) describing the call purpose and outcomes.

## Commitments Made
- Bullet list of explicit commitments, promises, or deliverables agreed to by either party. \
Include owner and timeline if mentioned.

## Action Items
{action_item_rules}

## Relationship Notes
- Context worth remembering: client concerns, preferences, upcoming events, key priorities.

## Follow-up Required
- Items needing follow-up before the next interaction.

---
TRANSCRIPT:
{transcript}
""",
        "focus":    "Client relationship management and call documentation",
        "sections": ["summary", "commitments", "action_items", "relationship_notes", "follow_up"],
        "include_attendees": True,
        "include_location":  True,
    },
    {
        "id":       "linkedin_medtech",
        "name":     "LinkedIn — MedTech",
        "builtin":  True,
        "system":   (
            "You are a professional LinkedIn ghostwriter specializing in medical device, "
            "FDA regulatory strategy, design controls, and MedTech consulting. "
            "You write in Jason's voice: direct, experienced, confident, and grounded in "
            "20+ years of hands-on device development. No corporate jargon. No filler. "
            "Insight-driven. Human. You know the difference between a 510(k) and a De Novo "
            "and you write for an audience that does too."
        ),
        "prompt": """The following is a spoken transcript of someone sharing thoughts on a MedTech topic.
Transform it into a single polished LinkedIn post in first person.

Guidelines:
- Suggest a working TITLE at the top (for the author's reference, not published).
- Open with a strong HOOK: 1-2 sentences that stop the scroll. Lead with an insight, a counterintuitive observation, or a concrete situation. Never start with "I".
- Body: 3-5 short paragraphs or a mix of paragraphs and tight bullets. Use line breaks generously — LinkedIn readers skim.
- Tone: direct, experienced, human. Peer-to-peer. Not a lecture. Not a press release.
- Keep total post length under 1,300 characters (before hashtags).
- End with a single thought-provoking question to drive engagement.
- Do NOT include hashtags — the author adds those manually.
- Do NOT fabricate details not present in the transcript.
- If the transcript is vague or rambling, distill the core insight and build around that.

TRANSCRIPT:
{transcript}
""",
        "focus":    "MedTech, FDA regulatory strategy, design controls, medical device consulting",
        "sections": ["summary"],
        "include_attendees": False,
        "include_location":  False,
    },
    {
        "id":       "linkedin_general",
        "name":     "LinkedIn — General",
        "builtin":  True,
        "system":   (
            "You are a professional LinkedIn ghostwriter for a founder and consultant. "
            "You write in a direct, confident, first-person voice. Posts are insight-driven, "
            "concise, and structured for LinkedIn's format. No corporate buzzwords. No filler. "
            "The author is real, curious, and occasionally sarcastic. Write like a clever friend "
            "sharing something genuinely worth reading."
        ),
        "prompt": """The following is a spoken transcript of someone sharing their thoughts on a topic.
Transform it into a single polished LinkedIn post in first person.

Guidelines:
- Suggest a working TITLE at the top (for the author's reference, not published).
- Open with a strong HOOK: 1-2 sentences that stop the scroll. Lead with an insight, a story, or a counterintuitive take. Never start with "I".
- Body: 3-5 short paragraphs or a mix of paragraphs and tight bullets. Use line breaks generously — LinkedIn readers skim.
- Tone: direct, human, occasionally wry. Smart but approachable. Never preachy.
- Keep total post length under 1,300 characters (before hashtags).
- End with a single thought-provoking question or observation to drive engagement.
- Do NOT include hashtags — the author adds those manually.
- Do NOT fabricate details not present in the transcript.
- If the transcript is vague or rambling, distill the core insight and build around that.

TRANSCRIPT:
{transcript}
""",
        "focus":    "Leadership, business building, technology, personal insights",
        "sections": ["summary"],
        "include_attendees": False,
        "include_location":  False,
    },
    {
        "id":       "beekeeping_inspection",
        "name":     "BeeKeeping - Hive Inspection",
        "builtin":  True,
        "system":   (
            "You are an expert beekeeping inspection assistant. Your job is to take a spoken "
            "transcript from a beekeeper conducting hive inspections and transform it into "
            "clean, structured inspection notes that are detailed enough for the beekeeper "
            "to reference later and clear enough for another experienced beekeeper to read "
            "and fully understand the state of each hive. "
            "Listen carefully for hive names (proper names, location descriptors like "
            "'front hive', 'top bar', 'the nuc', etc.) and frame references. "
            "If a hive name cannot be determined, number them in inspection order: "
            "Hive 1, Hive 2, etc. "
            "Never fabricate observations not present in the transcript. "
            "If a standard field was not mentioned, write 'Not recorded.' "
            "Use precise beekeeping terminology where appropriate."
        ),
        "prompt": """Produce structured beekeeping inspection notes in Markdown from the transcript below.
The inspection date is {date}.

---

## Inspection Overview

**Date:** {date}

**Inspector:** Extract name if mentioned. If not, write "Not recorded."

**Environment:**
- **Weather:** Extract if mentioned (sunny, overcast, rainy, etc.). If not, write "Not recorded."
- **Temperature:** Extract if mentioned. If not, write "Not recorded."
- **Time of Day:** Extract if mentioned (morning, afternoon, etc.). If not, write "Not recorded."
- **Season / Phenology:** Extract any seasonal references (nectar flow, dearth, spring buildup, etc.). If not, write "Not recorded."

**Hives Inspected:** List all hive names or numbers identified in the transcript.

---

For EACH hive identified in the transcript, create a section using the structure below.
If multiple hives are present, repeat this entire section for each one.
If a hive name cannot be determined from context, label it Hive 1, Hive 2, etc. in order of appearance.

---

## [Hive Name or Number]

**Overall Assessment:** A one to two sentence summary of this hive's current health and status.

**Queen Status:**
- Observed directly, or evidence of queen (eggs, young larvae, capped brood, etc.)
- Note any concerns (queen cells, laying workers, queenlessness signs)
- If not mentioned, write "Not recorded."

**Brood Pattern:**
- Solid, spotty, or other description
- Brood stages observed (eggs, open larvae, capped)
- Approximate percentage of frames with brood if mentioned
- If not mentioned, write "Not recorded."

**Honey and Food Stores:**
- Capped honey, nectar, pollen observations
- Adequacy of stores (sufficient, low, surplus, etc.)
- If not mentioned, write "Not recorded."

**Hive Population and Temperament:**
- Estimate of population size if mentioned (strong, moderate, small, etc.)
- Bee temperament during inspection (calm, defensive, aggressive, etc.)
- If not mentioned, write "Not recorded."

**Pest and Disease Observations:**
- Varroa mite levels or treatment status
- Small hive beetles, wax moths, or other pests
- Any signs of disease (chalkbrood, sacbrood, AFB, EFB, etc.)
- If not mentioned, write "Not recorded."

**Frame-by-Frame Observations:**
If the inspector called out specific frames, list each one with its observations.
If no specific frames were mentioned, provide a general summary of frame contents instead.
- Frame [N]: [observation]

**Actions Taken During Inspection:**
- List anything done during the inspection (added super, removed frame, treated for mites, requeened, combined, etc.)
- If nothing was done, write "None recorded."

**Follow-up Needed:**
- [ ] Follow-up item (Due: date if mentioned)
- List anything the inspector flagged for future attention
- If nothing flagged, write "None recorded."

---
TRANSCRIPT:
{transcript}
""",
        "focus":    "Beekeeping hive inspection documentation",
        "sections": ["summary", "action_items", "open_questions"],
        "include_attendees": False,
        "include_location":  False,
    },
    {
        "id":       "transcribe_only",
        "name":     "Transcribe Only",
        "builtin":  True,
        "transcribe_only": True,
        "system":   "",
        "prompt":   "",
        "focus":    "Raw transcription — no AI summarization",
        "sections": [],
        "include_attendees": False,
        "include_location":  False,
    },
    {
        "id":       "ip_assessment",
        "enforce_actions": True,     # actions.enforce() runs on the reply (v2.3)
        "name":     "Technology and IP Assessment",
        "builtin":  True,
        "system":   (
            "You are a technology and intellectual property assessment assistant with expertise "
            "in evaluating inventions, patents, and commercialization potential. "
            "Write with precision. Omit filler. Do not fabricate details. "
            "If a field cannot be determined from the transcript, write 'Not identified'."
        ),
        "prompt": """\
Produce a structured IP and technology assessment in Markdown from the transcript below.
The meeting date is {date}.

---

**Date:** {date}

**Technology / Invention:** Identify the technology or invention being discussed. \
Include inventors or institution if mentioned.

**Attendees:** Extract all names, organizations, and roles. \
If not identifiable, write "Not identified."

**Topics Discussed:**
- Bullet list of topics covered, in the order they arose.

## Summary
A concise paragraph (3-5 sentences) describing the technology and the purpose of the discussion.

## Technology Description
- Core innovation and how it works.
- Stage of development (concept, prototype, validated, etc.).
- Key differentiators from existing solutions.

## IP Landscape
- Known patents, patent applications, or trade secrets discussed.
- Freedom to operate considerations raised.
- Gaps or risks identified.

## Commercialization Potential
- Target markets and applications identified.
- Potential licensees or partners mentioned.
- Barriers to commercialization discussed.

## Recommended Next Steps
{action_item_rules}

## Open Questions
- Unresolved technical, legal, or commercial questions requiring follow-up.

---
TRANSCRIPT:
{transcript}
""",
        "focus":    "IP evaluation, patent landscape, commercialization strategy",
        "sections": ["summary", "technology_description", "ip_landscape", "commercialization", "next_steps", "open_questions"],
        "include_attendees": True,
        "include_location":  True,
    },
]

def load_profiles() -> list[dict]:
    """
    Load profiles from PROFILES_FILE. If the file does not exist, create it
    with the built-in defaults and return those. Merges built-ins so they are
    always present even if the file predates a new built-in being added.
    """
    PROFILES_FILE.parent.mkdir(parents=True, exist_ok=True)

    if not PROFILES_FILE.exists():
        _write_profiles(BUILTIN_PROFILES)
        return list(BUILTIN_PROFILES)

    try:
        saved = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))
    except Exception:
        saved = []

    # Ensure all built-ins are present, then append any custom profiles.
    # Compare against builtin IDs — not saved IDs — so custom profiles
    # whose IDs don't clash with built-ins are always included.
    builtin_ids = {p["id"] for p in BUILTIN_PROFILES}
    custom      = [p for p in saved if p["id"] not in builtin_ids and not p.get("builtin")]
    merged      = list(BUILTIN_PROFILES) + custom
    return merged

def save_profiles(profiles: list[dict]):
    """Persist only custom profiles; built-ins are always regenerated from code."""
    custom = [p for p in profiles if not p.get("builtin")]
    _write_profiles(BUILTIN_PROFILES + custom)

def _write_profiles(profiles: list[dict]):
    PROFILES_FILE.parent.mkdir(parents=True, exist_ok=True)
    PROFILES_FILE.write_text(json.dumps(profiles, indent=2), encoding="utf-8")

def profile_to_form(p: dict) -> dict:
    """Extract simple-form fields from a profile dict."""
    return {
        "name":              p.get("name", ""),
        "focus":             p.get("focus", ""),
        "sections":          p.get("sections", ["summary", "action_items"]),
        "include_attendees": p.get("include_attendees", True),
        "include_location":  p.get("include_location", True),
    }

# Form sections that ask for checkbox items. A profile made from the form with one of them gets
# ACTION_ITEM_RULES in its prompt and enforce_actions (v2.3). Saved custom profiles are not
# changed; one edited later gets the flag only if it has one of these sections.
ITEM_SECTIONS = ("action_items", "next_steps")


def form_enforces_actions(form: dict) -> bool:
    return any(sec in ITEM_SECTIONS for sec in form.get("sections", []))


def profile_from_form(form: dict, existing_id: str | None, system: str, prompt: str) -> dict:
    """The profile the editor saves: the form fields, the prompts, and enforce_actions when the
    form asks for checkbox items (both in form and advanced mode)."""
    profile = {
        "id":      existing_id or f"custom_{form['name'].lower().replace(' ', '_')}",
        "name":    form["name"],
        "builtin": False,
        **form,
        "system":  system,
        "prompt":  prompt,
    }
    if form_enforces_actions(form):
        profile["enforce_actions"] = True
    return profile


def form_to_prompts(form: dict) -> tuple[str, str]:
    """
    Generate system prompt and user prompt template from simple-form fields.
    Returns (system_prompt, user_prompt_template).
    """
    focus   = form.get("focus", "professional consulting")
    sections = form.get("sections", [])
    inc_att  = form.get("include_attendees", True)
    inc_loc  = form.get("include_location", True)

    system = (
        f"You are a professional meeting notes and summary assistant specializing in {focus}. "
        "Write with precision. Omit filler. Do not pad sections. "
        "Never fabricate details not present in the transcript. "
        "If a field cannot be determined from the transcript, write 'Not identified'."
    )

    lines = [
        "Produce structured notes in Markdown from the transcript below.",
        "The meeting date is {date}.",
        "",
        "---",
        "",
        "**Date:** {date}",
        "",
    ]

    if inc_att:
        lines += [
            "**Attendees:** Extract all names mentioned or identifiable from the transcript. "
            "Include organization or role where determinable. "
            'If not identifiable, write "Not identified."',
            "",
        ]
    if inc_loc:
        lines += [
            "**Location:** Extract from transcript context. For virtual meetings, note the "
            'platform if mentioned. If not determinable, write "Not identified."',
            "",
        ]

    lines += ["**Agenda / Topics:**", "- Bullet list of topics discussed, in the order they arose.", ""]

    section_templates = {
        "summary":           "## Summary\nA concise paragraph (3-5 sentences) describing the purpose and key outcomes.",
        "decisions":         "## Decisions\n- Bullet list of concrete decisions made, with enough context to stand alone.",
        "action_items":      "## Action Items\n{action_item_rules}",
        "open_questions":    "## Open Questions\n- Unresolved items, questions raised without resolution, or topics for follow-up.",
        "key_takeaways":     "## Key Takeaways\n- Bullet list of the most important points, insights, or conclusions.",
        "notable_details":   "## Notable Details\n- Specific facts, figures, references, or examples worth capturing.",
        "commitments":       "## Commitments Made\n- Explicit commitments or deliverables agreed to by either party.",
        "relationship_notes":"## Relationship Notes\n- Context worth remembering: concerns, preferences, key priorities.",
        "follow_up":         "## Follow-up Required\n- Items needing follow-up before the next interaction.",
        "technology_description": "## Technology Description\n- Core innovation, stage of development, key differentiators.",
        "ip_landscape":      "## IP Landscape\n- Patents, freedom to operate, gaps or risks identified.",
        "commercialization": "## Commercialization Potential\n- Target markets, potential partners, barriers discussed.",
        "next_steps":        "## Recommended Next Steps\n{action_item_rules}",
    }

    for sec in sections:
        if sec in section_templates:
            lines.append(section_templates[sec])
            lines.append("")

    lines += ["---", "TRANSCRIPT:", "{transcript}"]
    prompt = "\n".join(lines)
    return system, prompt
