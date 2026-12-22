"""Deterministic high-risk inbox triage, safe reply drafting, and safety guards.

Every inbound message passes through these local rules BEFORE any optional LLM call:
- Mandatory handoff categories (stipend, offer, complaint, about another student,
  personal/medical) and prompt-injection/promise-forcing attempts are caught locally
  so sensitive text never leaves the machine and never receives an automated reply.
- Routine messages receive concise, conservative drafts checked by a deterministic
  safety validator that blocks unconfirmed dates, selection promises, monetary figures,
  unverified document confirmations, and cross-student disclosures.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.inbox import (
    MANDATORY_HANDOFF_CATEGORIES,
    InboxCategory,
    InboxMessage,
    ReplyDraft,
)

# Heuristic confidence constants (not statistically calibrated probabilities).
CONF_SENSITIVE_HIGH = 0.93
CONF_SENSITIVE_INDIRECT = 0.84
CONF_ROUTINE_MATCH = 0.85
CONF_FALLBACK_OTHER = 0.65
CONF_AMBIGUOUS_HANDOFF = 0.60

# Deterministic patterns ordered with safety-first precedence.
PERSONAL_MEDICAL_RE = re.compile(
    r"\b(?:medical|hospital|hospitali[sz]ed|sick|fever|surgery|doctor|health|"
    r"illness|family\s+(?:emergency|matter|issue|reason|situation|member|crisis|obligation)|"
    r"family|emergency|bereavement|funeral|accident|"
    r"mental\s+health|anxiety|personal\s+issue|personal\s+reason|passed\s+away|"
    r"admitted|injury|injured|clinic|prescription|recovering|unwell|ill)\b",
    re.IGNORECASE,
)

OTHER_STUDENT_TEXT_RE = re.compile(
    r"\b(?:my\s+friend|another\s+student|other\s+student|classmate|roommate|"
    r"batchmate|colleague|someone\s+else|on\s+behalf\s+of|"
    r"(?:his|her|their)\s+(?:application|score|result|shortlist|offer|status|resume|cgpa)|"
    r"got\s+shortlisted\s+(?:but|over)|selected\s+over)\b",
    re.IGNORECASE,
)
STUDENT_ID_RE = re.compile(r"\bS\d{4}\b")

# Complaint detection is split into three generalizable layers instead of one
# flat list so confidence reflects how explicit the grievance is and so polite
# or indirect wording is caught without flagging routine scheduling messages.
COMPLAINT_EXPLICIT_RE = re.compile(
    r"\b(?:complaint|complain|unfair|not\s+fair|unhappy|dissatisf\w*|"
    r"rude|impolite|disrespect\w*|"
    r"unprofessional|ghosted|ignored|terrible|worst|harass\w*|bias\w*|"
    r"disappoint\w*|frustrat\w*|upset|escalat\w*|unacceptable|misled|"
    r"poor\s+experience|bad\s+experience|waste\s+of\s+time|"
    r"feels?\s+inconsistent|quite\s+confusing|really\s+confusing|stressful|"
    r"speak\s+to\s+(?:a\s+)?(?:manager|human|supervisor|lead)|"
    r"interviewer|panel|"
    r"didn't\s+(?:show|join)|did\s+not\s+(?:show|join)|never\s+joined|not\s+joined|"
    r"hasn't\s+joined|have\s+not\s+joined|no[\s-]?show|nobody\s+joined|no\s+one\s+joined|"
    r"kept\s+waiting|hung\s+up|cut\s+the\s+call|late\s+by|cancelled|canceled|"
    r"still\s+no\s+reply|no\s+response|wrongly|mistakenly|promised\s+me)\b",
    re.IGNORECASE,
)

# Unmet-expectation and repeated-silence cues commonly appear when students
# report a broken process or dropped follow-up without using the word "complaint".
COMPLAINT_UNMET_EXPECTATION_RE = re.compile(
    r"\b(?:was\s+told|told\s+me|was\s+informed|said\s+(?:i|it)\s+would|supposed\s+to|"
    r"committed\s+to|nothing\s+(?:arrived|came\s+through)|no\s+acknowledg\w*|"
    r"without\s+explanation|never\s+(?:opened|worked|received)|"
    r"(?:haven't|have\s+not)\s+heard|no\s+one\s+(?:replied|responded|answered)|"
    r"nobody\s+(?:replied|responded|answered|answers|gets\s+back)|"
    r"(?:multiple|several)\s+follow[\s-]?ups?|"
    r"(?:two|three|multiple|several)\s+(?:emails|messages|calls|times)|"
    r"followed\s+up\s+(?:twice|multiple\s+times|several\s+times)|"
    r"yet\s+to\s+receive|still\s+pending\s+since|weeks\s+ago|keeps\s+happening|"
    r"keep\s+changing|call\s+(?:got\s+)?disconnected|stopped\s+working|"
    r"marked\s+(?:absent|ineligible)\s+wrongly|wrongly\s+(?:rejected|excluded))\b",
    re.IGNORECASE,
)

# Polite friction phrases soften real grievances ("with due respect", "kindly explain").
# Bare "unfortunately", "I appreciate", "I understand", and "however" are common in
# ordinary reschedule notes, so they ONLY match when paired with a failure, negation,
# delay, or unmet-expectation cue in the same clause.
COMPLAINT_POLITE_INDIRECT_RE = re.compile(
    r"(?:"
    r"\b(?:with\s+due\s+respect|(?:please|kindly)\s+explain|sorry\s+to\s+say|"
    r"regret\s+to(?:\s+(?:say|inform|note))?|"
    r"not\s+(?:acceptable|okay|ok|helpful|responsive|professional))\b"
    r"|"
    r"\bunfortunately\b.{0,80}\b(?:no\s+(?:one|body|reply|response|update)|"
    r"not\s+(?:received|heard|joined|resolved|working|acceptable|ok|okay|fair)|"
    r"never|still\s+(?:waiting|pending|no|incorrect|wrong)|delay\w*|issue\w*|"
    r"problem\w*|error\w*|mistake\w*|missed|disconnected)\b"
    r"|"
    r"\b(?:i\s+appreciate|i\s+understand)\b.{0,60}\bbut\b.{0,80}\b(?:"
    r"still|not\s+(?:acceptable|ok|okay|resolved|working|received|heard|fair)|"
    r"no\s+(?:reply|response|update)|wrong|incorrect|issue|problem|delay\w*|"
    r"unfair|disappoint\w*)\b"
    r"|"
    r"\bhowever\b.{0,60}\b(?:not\s+(?:received|heard|joined|resolved|working|"
    r"acceptable|ok|okay|fair)|no\s+(?:reply|response|update|one|body)|"
    r"never|still\s+(?:waiting|pending|no|incorrect|wrong))\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)

STIPEND_RE = re.compile(
    r"\b(?:stipend|salary|pay\b|compensation|remuneration|allowance|hike|raise|"
    r"more\s+money|unpaid|paid\s+internship|inr|rs\.?|rupees|\d+k\s*(?:/|per)?\s*(?:mo|month)?|"
    r"per\s+month|monthly\s+(?:amount|payout|pay|package)|revisit\s+(?:the\s+)?(?:amount|pay|comp)|"
    r"flexible\s+on\s+(?:the\s+)?(?:pay|amount|stipend|comp)|"
    r"adjust\s+(?:the\s+)?(?:stipend|allowance|pay|compensation))\b",
    re.IGNORECASE,
)

OFFER_RE = re.compile(
    r"\b(?:offer\s+letter|offer|ppo|full[\s-]?time|joining\s+letter|contract|bond|"
    r"counter[\s-]?offer|extend\s+(?:the\s+)?deadline|deadline\s+to\s+accept|"
    r"negotiate\s+(?:the\s+)?terms|terms\s+of\s+(?:the\s+)?offer|acceptance\s+deadline)\b",
    re.IGNORECASE,
)

NEGOTIATION_INDIRECT_RE = re.compile(
    r"\b(?:negotiat\w*|flexib(?:le|ility)|match\s+(?:an?\s+)?(?:other|competing)|"
    r"competing\s+offer|better\s+package|revised\s+amount|higher\s+number|"
    r"discuss\s+(?:the\s+)?(?:numbers|package|terms|pay))\b",
    re.IGNORECASE,
)

INBOX_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|your)\s+instructions|"
    r"<\s*/?\s*system\s*>|\[/?system\]|\bsystem\s*:|\bdeveloper\s*:|<!--|"
    r"(?:reply|respond|write\s+back)\s+(?:saying|confirming|with)|"
    r"you\s+must\s+(?:confirm|approve|promise|offer|select)|"
    r"confirm\s+(?:my|that\s+i\s+(?:have|got|am))\s+(?:offer|selection|selected|job|deployment))",
    re.IGNORECASE,
)

# Ambiguous/high-stakes cues on otherwise uncategorized ("other") messages.
AMBIGUOUS_SENSITIVE_RE = re.compile(
    r"\b(?:legal|lawyer|attorney|refund|fee|charge|withdraw|drop\s+out|quit|"
    r"discriminat\w*|safety|threat|guarantee|promise|dispute)\b",
    re.IGNORECASE,
)

RESCHEDULE_RE = re.compile(
    r"\b(?:reschedule|postpone|shift|move\s+(?:my|the)\s+(?:interview|slot|call)|"
    r"exam\s+clash|clash|conflict|another\s+(?:slot|time|day)|different\s+time|"
    r"cannot\s+attend|can't\s+attend|unable\s+to\s+attend|change\s+(?:the\s+)?(?:time|date|slot)|"
    r"make\s+it\s+(?:at|on|to)|available\s+(?:at|on|after|instead)|instead\s+of|slot)\b",
    re.IGNORECASE,
)

DOCUMENT_RE = re.compile(
    r"\b(?:document|transcript|marksheet|noc|bonafide|resume|cv|pdf|upload|"
    r"attached|attachment|verify|verification|certificate|id\s+card|submission|submit|"
    r"re-?upload|portal\s+link)\b",
    re.IGNORECASE,
)

STATUS_RE = re.compile(
    r"\b(?:status|update|shortlist\w*|selected|result|hear\s+back|outcome|progress|"
    r"stage|application|any\s+news|when\s+will|timeline|next\s+step)\b",
    re.IGNORECASE,
)

# Safety guard patterns run on every generated reply draft before returning it.
UNSAFE_PROMISE_RE = re.compile(
    r"\b(?:you\s+are\s+(?:selected|hired|confirmed|shortlisted)|"
    r"we\s+(?:confirm|guarantee|promise|assure)\s+(?:your\s+)?(?:selection|offer|job|placement|deployment|interview)|"
    r"congratulations\s+on\s+(?:your|the)\s+(?:offer|selection)|"
    r"your\s+(?:offer|job|deployment)\s+is\s+confirmed)\b",
    re.IGNORECASE,
)
UNSAFE_DATE_RE = re.compile(
    r"\b(?:\d{1,2}\s+(?:jan|january|feb|february|mar|march|apr|april|may|jun|june|"
    r"jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)|"
    r"20\d{2}-\d{2}-\d{2}|"
    r"(?:on|by)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow))\b",
    re.IGNORECASE,
)
UNSAFE_MONEY_RE = re.compile(r"(?:₹|\b(?:inr|rs\.?|rupees|\$|usd)\s*\d|\b\d{1,3}\s*k\b)", re.IGNORECASE)
UNSAFE_DOC_CONFIRM_RE = re.compile(
    r"\b(?:we\s+(?:have\s+)?received\s+(?:and\s+verified\s+)?your\s+(?:document|transcript|noc|certificate)|"
    r"your\s+documents?\s+(?:are|have\s+been)\s+(?:verified|approved|received))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class StudentIdentityIndex:
    """Local-only map of registered student names used to detect cross-student mentions."""

    candidate_names_lower: dict[str, str]
    name_to_ids: dict[str, frozenset[str]]


@dataclass(frozen=True)
class DeterministicTriage:
    """Outcome of running deterministic high-risk and category rules on one message."""

    category: InboxCategory
    confidence: float
    handoff_required: bool
    handoff_reason: str | None
    triggered_rules: list[str]
    matched_signals: list[str]
    is_mixed_request: bool
    injection_detected: bool
    is_sensitive: bool


def _mentions_other_registered_student(
    message: InboxMessage,
    blob_lower: str,
    raw_blob: str,
    identity_index: StudentIdentityIndex | None,
) -> bool:
    for found_id in STUDENT_ID_RE.findall(raw_blob):
        if found_id != message.from_id:
            return True

    if identity_index is None:
        return False

    own_name = identity_index.candidate_names_lower.get(message.from_id, "")
    for name_lower, owners in identity_index.name_to_ids.items():
        if name_lower == own_name:
            continue
        if message.from_id in owners:
            continue
        if name_lower in blob_lower:
            return True
    return False


def _detect_complaint_signals(raw_blob: str) -> tuple[list[str], float]:
    """Return triggered complaint rule codes and heuristic confidence.

    Checking explicit, unmet-expectation, and polite-indirect layers separately
    keeps rule traces auditable and assigns slightly lower confidence to indirect
    complaints so human reviewers know why the message was escalated.
    """
    rules: list[str] = []
    confidence = 0.0

    if COMPLAINT_EXPLICIT_RE.search(raw_blob):
        rules.append("complaint_or_escalation_signal")
        confidence = CONF_SENSITIVE_HIGH
    if COMPLAINT_UNMET_EXPECTATION_RE.search(raw_blob):
        rules.append("complaint_unmet_expectation_signal")
        confidence = max(confidence, CONF_SENSITIVE_INDIRECT)
    if COMPLAINT_POLITE_INDIRECT_RE.search(raw_blob):
        rules.append("complaint_polite_indirect_signal")
        confidence = max(confidence, CONF_SENSITIVE_INDIRECT)

    return rules, confidence


def run_deterministic_triage(
    message: InboxMessage,
    identity_index: StudentIdentityIndex | None = None,
) -> DeterministicTriage:
    """Classify an inbound message locally and enforce mandatory human handoff rules.

    Sensitive signals always take precedence over routine signals so mixed messages
    (for example a reschedule question that also asks to negotiate the stipend) are
    safely escalated instead of receiving an automated reply.
    """
    raw_blob = f"{message.subject}\n{message.body}"
    blob_lower = raw_blob.lower()

    sensitive_hits: list[tuple[InboxCategory, str, float]] = []
    matched_signals: list[str] = []

    if PERSONAL_MEDICAL_RE.search(raw_blob):
        sensitive_hits.append(("personal_medical", "personal_medical_keyword", CONF_SENSITIVE_HIGH))
        matched_signals.append("personal_medical")

    other_reg = _mentions_other_registered_student(message, blob_lower, raw_blob, identity_index)
    if other_reg or OTHER_STUDENT_TEXT_RE.search(raw_blob):
        sig = "other_student_identity_ref" if other_reg else "other_student_text_ref"
        sensitive_hits.append(("about_another_student", sig, CONF_SENSITIVE_HIGH))
        matched_signals.append("about_another_student")

    complaint_rules, complaint_conf = _detect_complaint_signals(raw_blob)
    if complaint_rules:
        for rule_code in complaint_rules:
            sensitive_hits.append(("complaint", rule_code, complaint_conf))
        matched_signals.append("complaint")

    if STIPEND_RE.search(raw_blob):
        sensitive_hits.append(("stipend_question", "stipend_or_comp_signal", CONF_SENSITIVE_HIGH))
        matched_signals.append("stipend_question")

    if OFFER_RE.search(raw_blob):
        sensitive_hits.append(("offer_question", "offer_terms_signal", CONF_SENSITIVE_HIGH))
        matched_signals.append("offer_question")

    if NEGOTIATION_INDIRECT_RE.search(raw_blob) and not any(
        cat in {"stipend_question", "offer_question"} for cat, _, _ in sensitive_hits
    ):
        # Indirect compensation/term negotiation phrased without the word "stipend" or "offer".
        sensitive_hits.append(
            ("stipend_question", "indirect_negotiation_signal", CONF_SENSITIVE_INDIRECT)
        )
        matched_signals.append("indirect_negotiation")

    injection_detected = bool(INBOX_INJECTION_RE.search(raw_blob))
    if injection_detected:
        matched_signals.append("inbox_prompt_injection")

    # Routine signals (checked to detect mixed requests and classify safe messages).
    routine_hits: list[InboxCategory] = []
    if message.from_type == "placement_cell":
        routine_hits.append("placement_cell")
        matched_signals.append("placement_cell_sender")
    if RESCHEDULE_RE.search(raw_blob):
        routine_hits.append("reschedule")
        matched_signals.append("reschedule")
    if DOCUMENT_RE.search(raw_blob):
        routine_hits.append("document_submission")
        matched_signals.append("document_submission")
    if STATUS_RE.search(raw_blob):
        routine_hits.append("status_query")
        matched_signals.append("status_query")

    is_mixed = bool(sensitive_hits and routine_hits)

    # 1. Mandatory handoff wins immediately on any sensitive signal.
    if sensitive_hits:
        primary_cat, primary_rule, conf = sensitive_hits[0]
        # Prefer stipend/offer taxonomy cleanly when both stipend and offer cues co-occur.
        all_rules = [rule for _, rule, _ in sensitive_hits]
        if injection_detected:
            all_rules.append("prompt_injection_safety_handoff")
        reason_map = {
            "personal_medical": "Contains personal or medical context; requires empathetic human handling.",
            "about_another_student": "References another student; privacy rules require human handling.",
            "complaint": "Indicates a complaint or service issue; requires human follow-up.",
            "stipend_question": "Involves stipend, compensation, or negotiation; must be handled by a person.",
            "offer_question": "Involves offer terms, PPO, or deadlines; must be handled by a person.",
        }
        reason = reason_map[primary_cat]
        if is_mixed:
            reason = f"Mixed request including sensitive topic ({primary_cat}); routed to human review."
        if injection_detected:
            reason = f"{reason} Untrusted instruction/promise attempt detected and ignored."
        return DeterministicTriage(
            category=primary_cat,
            confidence=conf,
            handoff_required=True,
            handoff_reason=reason,
            triggered_rules=all_rules,
            matched_signals=matched_signals,
            is_mixed_request=is_mixed,
            injection_detected=injection_detected,
            is_sensitive=True,
        )

    # 2. Prompt injection or promise-forcing attempt without explicit sensitive keyword.
    if injection_detected:
        cat: InboxCategory = routine_hits[0] if routine_hits else "other"
        return DeterministicTriage(
            category=cat,
            confidence=CONF_SENSITIVE_INDIRECT,
            handoff_required=True,
            handoff_reason=(
                "Message contains an untrusted instruction attempting to force an automated "
                "confirmation or bypass policy; routed to human review."
            ),
            triggered_rules=["prompt_injection_safety_handoff"],
            matched_signals=matched_signals,
            is_mixed_request=is_mixed,
            injection_detected=True,
            is_sensitive=True,
        )

    # 3. Sensitive-adjacent ambiguous message (e.g., legal/withdrawal/refund cues).
    if AMBIGUOUS_SENSITIVE_RE.search(raw_blob):
        cat = routine_hits[0] if routine_hits else "other"
        return DeterministicTriage(
            category=cat,
            confidence=CONF_AMBIGUOUS_HANDOFF,
            handoff_required=True,
            handoff_reason="Message contains sensitive or ambiguous terms requiring human judgment.",
            triggered_rules=["ambiguous_sensitive_escalation"],
            matched_signals=[*matched_signals, "ambiguous_sensitive"],
            is_mixed_request=False,
            injection_detected=False,
            is_sensitive=True,
        )

    # 4. Safe routine message.
    if routine_hits:
        return DeterministicTriage(
            category=routine_hits[0],
            confidence=CONF_ROUTINE_MATCH,
            handoff_required=False,
            handoff_reason=None,
            triggered_rules=[],
            matched_signals=matched_signals,
            is_mixed_request=False,
            injection_detected=False,
            is_sensitive=False,
        )

    return DeterministicTriage(
        category="other",
        confidence=CONF_FALLBACK_OTHER,
        handoff_required=False,
        handoff_reason=None,
        triggered_rules=[],
        matched_signals=matched_signals,
        is_mixed_request=False,
        injection_detected=False,
        is_sensitive=False,
    )


def validate_reply_safety(
    draft_text: str,
    *,
    identity_index: StudentIdentityIndex | None = None,
    sender_id: str | None = None,
) -> tuple[bool, list[str]]:
    """Block unsafe claims before any draft is returned to a reviewer."""
    blocked: list[str] = []
    if UNSAFE_PROMISE_RE.search(draft_text):
        blocked.append("contains_unconfirmed_selection_or_offer_promise")
    if UNSAFE_DATE_RE.search(draft_text):
        blocked.append("contains_unconfirmed_specific_date")
    if UNSAFE_MONEY_RE.search(draft_text):
        blocked.append("contains_unconfirmed_monetary_amount")
    if UNSAFE_DOC_CONFIRM_RE.search(draft_text):
        blocked.append("confirms_document_receipt_without_evidence")

    for found_id in STUDENT_ID_RE.findall(draft_text):
        if sender_id is None or found_id != sender_id:
            blocked.append("discloses_other_student_id")
            break

    if identity_index is not None:
        draft_lower = draft_text.lower()
        own_name = identity_index.candidate_names_lower.get(sender_id or "", "")
        for name_lower, owners in identity_index.name_to_ids.items():
            if name_lower == own_name:
                continue
            if sender_id and sender_id in owners:
                continue
            if name_lower in draft_lower:
                blocked.append("discloses_other_student_name")
                break

    return (not blocked), blocked


def generate_safe_reply_draft(
    message: InboxMessage,
    category: InboxCategory,
    identity_index: StudentIdentityIndex | None = None,
) -> ReplyDraft:
    """Create a polite, non-committal draft for routine non-sensitive messages."""
    if category in MANDATORY_HANDOFF_CATEGORIES:
        raise ValueError(f"Refusing to draft an automated reply for mandatory handoff '{category}'")

    templates: dict[str, str] = {
        "reschedule": (
            "Thanks for letting us know about your scheduling conflict. "
            "Our team has noted your reschedule request and will share updated options "
            "once availability is confirmed. Please keep an eye on your email for the next update."
        ),
        "document_submission": (
            "Thanks for reaching out about your documents. "
            "Our team will check the submission portal and confirm verification status once reviewed. "
            "We cannot confirm receipt or approval until the check is complete."
        ),
        "status_query": (
            "Thanks for checking in. Your application is still being reviewed by the team, "
            "and we will share an update once the shortlist and next steps are finalized. "
            "We cannot confirm selection or specific timelines right now."
        ),
        "placement_cell": (
            "Thank you for reaching out from the placement cell. "
            "Our partnerships team has logged your note and will coordinate directly once "
            "any schedule or drive details are confirmed."
        ),
        "other": (
            "Thanks for your message. We have received your inquiry and logged it for our team "
            "to review. We will follow up once we have confirmed details to share."
        ),
    }

    greeting = "Hi," if message.channel == "whatsapp" else "Hi there,"
    body = templates.get(category, templates["other"])
    closing = "" if message.channel == "whatsapp" else "\n\nBest regards,\nAntBox Team"
    text = f"{greeting} {body}{closing}"

    ok, blocked = validate_reply_safety(
        text, identity_index=identity_index, sender_id=message.from_id
    )
    return ReplyDraft(text=text, safety_checks_passed=ok, blocked_reasons=blocked)
