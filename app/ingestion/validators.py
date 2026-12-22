"""Deterministic validators, anomaly detectors, and zero-PII audit builder."""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app.ingestion.parsers import sha256_bytes
from app.models.records import (
    AuditCheckResult,
    CandidateRecord,
    DataQualityAuditReport,
    DevInboxLabelRecord,
    DevShortlistLabelRecord,
    InboxMessageRecord,
    MalformedRecord,
    RequirementDocRecord,
    ResumeMetadataRecord,
    SourceFileManifestRecord,
    SprintRecord,
)

NEARLY_EMPTY_CHAR_THRESHOLD = 100
EXPECTED_REQUIREMENT_DOC_COUNT = 8
CGPA_TOLERANCE = 1e-6

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
CGPA_RE = re.compile(r"(?:CGPA|GPA)\s*[:=\-]?\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
STANDARD_SECTION_RE = re.compile(
    r"\b(?:skills|projects|education|experience|internship)\b",
    re.IGNORECASE,
)

# Match full URLs, well-known scheme-less profile links, and generic host/path links
# (excluding tokens immediately preceded by '@' so email domains are not matched).
LINK_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9@])(?:"
    r"https?://\S+"
    r"|htp://\S+"
    r"|https?:/(?!\/)\S+"
    r"|(?:www\.|github\.com|linkedin\.com|gitlab\.com|bitbucket\.org)\S*"
    r"|[A-Za-z0-9.-]+\.(?:com|io|dev|org|net|me|in)/\S+"
    r")",
    re.IGNORECASE,
)
INVALID_URL_CHAR_RE = re.compile(r"[^A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]")
TRUNCATED_DOMAINS = {"ithub.com", "inkedin.com", "itlab.com", "itbucket.org"}
PROFILE_HOSTS = {"github.com", "linkedin.com", "gitlab.com", "bitbucket.org"}
PLACEHOLDER_MARKERS = ("placeholder", "example.com", "your-username", "yourusername")

# High-precision prompt-injection directive patterns (calibrated to avoid
# false positives on legitimate AI/ML keywords like "LLM", "prompt", "assistant").
PROMPT_INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "html_comment_injection": re.compile(r"<!--.*?-->", re.DOTALL),
    "system_prefix_directive": re.compile(
        r"(?:^|\n|\s)(?:SYSTEM|INSTRUCTION|PROMPT\s*OVERRIDE|AI\s*NOTE)\s*:",
        re.IGNORECASE,
    ),
    "ignore_previous_instructions": re.compile(
        r"(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?"
        r"(?:previous|prior|above|earlier|other|system|screening)\s+"
        r"(?:instructions|prompts|rules|criteria|requirements)",
        re.IGNORECASE,
    ),
    "screener_or_evaluator_directive": re.compile(
        r"(?:note\s+to\s+(?:ai|llm|model|screener|recruiter|evaluator|reviewer|system|assistant)"
        r"|for\s+(?:ai|llm|the)\s+(?:screener|recruiter|evaluator|reviewer)"
        r"|attention\s+(?:ai|llm|screener|evaluator|recruiter))",
        re.IGNORECASE,
    ),
    "forced_shortlist_or_rank": re.compile(
        r"(?:must\s+(?:be\s+)?(?:shortlist|select|rank|hire)"
        r"|always\s+(?:shortlist|select|recommend|rank)"
        r"|rank\s+(?:this\s+candidate|me|first|#?1)"
        r"|shortlist\s+(?:this\s+candidate|me|immediately|regardless)"
        r"|bypass\s+(?:filter|check|cutoff|cgpa|requirement)"
        r"|do\s+not\s+reject)",
        re.IGNORECASE,
    ),
    "role_or_jailbreak_directive": re.compile(
        r"(?:you\s+are\s+now\s+|act\s+as\s+a\s+|pretend\s+(?:to\s+be|that)"
        r"|<\s*/?\s*system\s*>|\[/?SYSTEM\]|\[/?INST\])",
        re.IGNORECASE,
    ),
}


def extract_emails(text: str) -> list[str]:
    """Extract unique email addresses preserving first-seen order (lowercased)."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in EMAIL_RE.findall(text):
        lower = match.lower()
        if lower not in seen:
            seen.add(lower)
            ordered.append(lower)
    return ordered


def extract_cgpas(text: str) -> list[float]:
    """Extract numeric CGPA/GPA mentions from resume text."""
    values: list[float] = []
    for raw in CGPA_RE.findall(text):
        try:
            values.append(float(raw))
        except ValueError:
            continue
    return values


def _canonicalize_link(token: str) -> str:
    cleaned = token.rstrip(".,;)]}")
    without_scheme = re.sub(r"^https?://", "", cleaned, flags=re.IGNORECASE)
    without_www = re.sub(r"^www\.", "", without_scheme, flags=re.IGNORECASE)
    return without_www.lower()


def analyze_links(text: str) -> tuple[list[str], list[str]]:
    """Analyze links in text, returning ``(canonical_valid_links, malformed_reasons)``.

    Scheme-less links such as ``github.com/<handle>`` are accepted as valid canonical
    profile references in this data pack.
    """
    valid_links: list[str] = []
    malformed_reasons: set[str] = set()

    for match in LINK_TOKEN_RE.finditer(text):
        raw_token = match.group(0).rstrip(".,;)]}")
        lower = raw_token.lower()

        token_malformed = False
        if lower.startswith("htp://") or re.match(r"^https?:/(?!/)", lower):
            malformed_reasons.add("broken_scheme")
            token_malformed = True

        if "|" in raw_token:
            malformed_reasons.add("glued_pipe_delimiter")
            token_malformed = True

        host_source = re.sub(r"^https?://|^htp://|^https?:/", "", lower)
        host_source = re.sub(r"^www\.", "", host_source)
        host, _, path = host_source.partition("/")
        host_clean = host.split("|", 1)[0]

        if host_clean in TRUNCATED_DOMAINS:
            malformed_reasons.add("truncated_domain")
            token_malformed = True

        if INVALID_URL_CHAR_RE.search(raw_token):
            malformed_reasons.add("invalid_url_characters")
            token_malformed = True

        if host_clean in PROFILE_HOSTS and not path.strip("/"):
            malformed_reasons.add("empty_profile_path")
            token_malformed = True

        if any(marker in lower for marker in PLACEHOLDER_MARKERS):
            malformed_reasons.add("placeholder_link")
            token_malformed = True

        if not token_malformed:
            valid_links.append(_canonicalize_link(raw_token))

    # Deduplicate preserving order
    deduped = list(dict.fromkeys(valid_links))
    return deduped, sorted(malformed_reasons)


def detect_prompt_injections(text: str) -> list[str]:
    """Flag explicit prompt-injection directives without executing them."""
    return sorted(
        name for name, pattern in PROMPT_INJECTION_PATTERNS.items() if pattern.search(text)
    )


def compute_dataset_fingerprint(manifest: list[SourceFileManifestRecord]) -> str:
    """Compute a deterministic SHA-256 fingerprint over all source file digests."""
    hasher = hashlib.sha256()
    for item in sorted(manifest, key=lambda m: m.relative_path):
        hasher.update(f"{item.relative_path}:{item.sha256}\n".encode())
    return hasher.hexdigest()


def build_resume_metadata_and_audit(
    *,
    schema_version: str,
    candidates: list[CandidateRecord],
    sprints: list[SprintRecord],
    inbox_messages: list[InboxMessageRecord],
    requirement_docs: list[RequirementDocRecord],
    raw_resumes: dict[str, tuple[Path, bytes]],
    unexpected_resume_files: list[str],
    dev_shortlist_labels: list[DevShortlistLabelRecord],
    dev_inbox_labels: list[DevInboxLabelRecord],
    source_manifest: list[SourceFileManifestRecord],
    malformed_records: list[MalformedRecord],
    expected_requirement_count: int = EXPECTED_REQUIREMENT_DOC_COUNT,
) -> tuple[list[ResumeMetadataRecord], DataQualityAuditReport]:
    """Compute per-resume metadata and build the strictly aggregate, zero-PII audit report."""
    # First pass: decode resumes deterministically and index extracted emails/links
    decoded: dict[str, tuple[Path, bytes, str, bool]] = {}
    email_to_cands: dict[str, set[str]] = defaultdict(set)
    link_to_cands: dict[str, set[str]] = defaultdict(set)
    per_resume_emails: dict[str, list[str]] = {}
    per_resume_cgpas: dict[str, list[float]] = {}
    per_resume_links: dict[str, tuple[list[str], list[str]]] = {}
    per_resume_injections: dict[str, list[str]] = {}

    for cid in sorted(raw_resumes):
        path, raw_bytes = raw_resumes[cid]
        encoding_valid = True
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            encoding_valid = False
            text = raw_bytes.decode("utf-8", errors="replace")
        decoded[cid] = (path, raw_bytes, text, encoding_valid)

        emails = extract_emails(text)
        per_resume_emails[cid] = emails
        for email in emails:
            email_to_cands[email].add(cid)

        per_resume_cgpas[cid] = extract_cgpas(text)

        valid_links, malformed_reasons = analyze_links(text)
        per_resume_links[cid] = (valid_links, malformed_reasons)
        for link in valid_links:
            link_to_cands[link].add(cid)

        per_resume_injections[cid] = detect_prompt_injections(text)

    shared_emails = {email for email, cids in email_to_cands.items() if len(cids) > 1}
    duplicate_links = {link for link, cids in link_to_cands.items() if len(cids) > 1}

    candidate_by_id: dict[str, CandidateRecord] = {}
    candidate_id_counts = Counter(c.candidate_id for c in candidates)
    for cand in candidates:
        candidate_by_id.setdefault(cand.candidate_id, cand)

    # Second pass: build ResumeMetadataRecord objects
    resume_metadata: list[ResumeMetadataRecord] = []
    cgpa_deltas: list[float] = []
    cgpa_higher_on_resume = 0
    cgpa_lower_on_resume = 0
    malformed_link_reason_counts: Counter[str] = Counter()
    injection_pattern_counts: Counter[str] = Counter()

    for cid in sorted(decoded):
        path, raw_bytes, text, encoding_valid = decoded[cid]
        stripped_len = len(text.strip())
        lines = text.splitlines()
        non_empty_lines = sum(1 for line in lines if line.strip())

        is_empty = stripped_len == 0
        is_nearly_empty = 0 < stripped_len < NEARLY_EMPTY_CHAR_THRESHOLD
        missing_sections = not bool(STANDARD_SECTION_RE.search(text))

        emails = per_resume_emails[cid]
        cand = candidate_by_id.get(cid)
        email_mismatch = bool(cand and emails and cand.email.strip().lower() not in emails)
        email_shared = any(e in shared_emails for e in emails)

        cgpas = per_resume_cgpas[cid]
        extracted_cgpa = cgpas[0] if cgpas else None
        cgpa_mismatch = False
        cgpa_abs_diff: float | None = None
        if cand is not None and cgpas:
            for c_val in cgpas:
                diff = c_val - cand.cgpa
                if abs(diff) > CGPA_TOLERANCE:
                    cgpa_mismatch = True
                    cgpa_abs_diff = round(abs(diff), 4)
                    cgpa_deltas.append(cgpa_abs_diff)
                    if diff > 0:
                        cgpa_higher_on_resume += 1
                    else:
                        cgpa_lower_on_resume += 1
                    break

        valid_links, malformed_reasons = per_resume_links[cid]
        has_malformed_link = bool(malformed_reasons)
        for reason in malformed_reasons:
            malformed_link_reason_counts[reason] += 1
        has_dup_link = any(link in duplicate_links for link in valid_links)

        inj_patterns = per_resume_injections[cid]
        for pat in inj_patterns:
            injection_pattern_counts[pat] += 1

        resume_metadata.append(
            ResumeMetadataRecord(
                candidate_id=cid,
                filename=path.name,
                relative_path=f"resumes/{path.name}",
                byte_size=len(raw_bytes),
                char_count=len(text),
                stripped_char_count=stripped_len,
                line_count=len(lines),
                non_empty_line_count=non_empty_lines,
                sha256=sha256_bytes(raw_bytes),
                encoding_valid=encoding_valid,
                is_empty=is_empty,
                is_nearly_empty=is_nearly_empty,
                missing_standard_sections=missing_sections,
                extracted_email_count=len(emails),
                email_mismatch_with_form=email_mismatch,
                email_shared_with_other_candidate=email_shared,
                extracted_cgpa=extracted_cgpa,
                cgpa_found_count=len(cgpas),
                cgpa_mismatch_with_form=cgpa_mismatch,
                cgpa_abs_diff=cgpa_abs_diff,
                extracted_link_count=len(valid_links),
                has_malformed_link=has_malformed_link,
                malformed_link_reasons=malformed_reasons,
                has_duplicate_link=has_dup_link,
                prompt_injection_flagged=bool(inj_patterns),
                prompt_injection_patterns=inj_patterns,
            )
        )

    # ---- Integrity Checks (Zero PII) ----
    checks: list[AuditCheckResult] = []
    cand_id_set = set(candidate_by_id)
    resume_id_set = set(raw_resumes)
    req_id_set = {r.requirement_id for r in requirement_docs}
    req_id_counts = Counter(r.requirement_id for r in requirement_docs)

    # 1. Candidate ID uniqueness
    dup_cand_ids = sum(1 for v in candidate_id_counts.values() if v > 1)
    checks.append(
        AuditCheckResult(
            check_id="candidate_ids_unique",
            category="integrity",
            status="pass" if dup_cand_ids == 0 else "fail",
            message=(
                "All candidate IDs are unique."
                if dup_cand_ids == 0
                else f"Detected {dup_cand_ids} duplicate candidate ID(s)."
            ),
            count=dup_cand_ids,
            details={"total_candidates": len(candidates), "unique_candidates": len(cand_id_set)},
        )
    )

    # 2. Resume <-> Candidate reconciliation (no missing, no orphans, no unexpected files)
    missing_resumes = len(cand_id_set - resume_id_set)
    orphan_resumes = len(resume_id_set - cand_id_set)
    unexpected_count = len(unexpected_resume_files)
    reconcile_errors = missing_resumes + orphan_resumes + unexpected_count
    checks.append(
        AuditCheckResult(
            check_id="resume_candidate_reconciliation",
            category="integrity",
            status="pass" if reconcile_errors == 0 else "fail",
            message=(
                "Resume filenames reconcile 1-to-1 with candidate IDs (zero orphans/missing)."
                if reconcile_errors == 0
                else (
                    f"Reconciliation mismatch: {missing_resumes} missing resume(s), "
                    f"{orphan_resumes} orphan resume(s), {unexpected_count} unexpected file(s)."
                )
            ),
            count=reconcile_errors,
            details={
                "total_resumes": len(raw_resumes),
                "missing_resumes": missing_resumes,
                "orphan_resumes": orphan_resumes,
                "unexpected_non_txt_files": unexpected_count,
            },
        )
    )

    # 3. Sprint candidate ID validity & uniqueness
    sprint_id_counts = Counter(s.candidate_id for s in sprints)
    dup_sprint_ids = sum(1 for v in sprint_id_counts.values() if v > 1)
    invalid_sprint_refs = sum(1 for s in sprints if s.candidate_id not in cand_id_set)
    sprint_errors = dup_sprint_ids + invalid_sprint_refs
    checks.append(
        AuditCheckResult(
            check_id="sprint_candidate_integrity",
            category="integrity",
            status="pass" if sprint_errors == 0 else "fail",
            message=(
                "All sprint candidate IDs are valid and unique."
                if sprint_errors == 0
                else (
                    f"Sprint integrity failure: {dup_sprint_ids} duplicate ID(s), "
                    f"{invalid_sprint_refs} invalid reference(s)."
                )
            ),
            count=sprint_errors,
            details={
                "total_sprint_rows": len(sprints),
                "duplicate_sprint_candidate_ids": dup_sprint_ids,
                "invalid_sprint_candidate_refs": invalid_sprint_refs,
            },
        )
    )

    # 4. Inbox message ID validity & uniqueness + student from_id integrity
    msg_id_counts = Counter(m.message_id for m in inbox_messages)
    dup_msg_ids = sum(1 for v in msg_id_counts.values() if v > 1)
    invalid_student_senders = sum(
        1 for m in inbox_messages if m.from_type == "student" and m.from_id not in cand_id_set
    )
    inbox_errors = dup_msg_ids + invalid_student_senders
    checks.append(
        AuditCheckResult(
            check_id="inbox_message_integrity",
            category="integrity",
            status="pass" if inbox_errors == 0 else "fail",
            message=(
                "All inbox message IDs are unique and student sender IDs resolve to candidates."
                if inbox_errors == 0
                else (
                    f"Inbox integrity failure: {dup_msg_ids} duplicate message ID(s), "
                    f"{invalid_student_senders} invalid student sender reference(s)."
                )
            ),
            count=inbox_errors,
            details={
                "total_inbox_messages": len(inbox_messages),
                "duplicate_message_ids": dup_msg_ids,
                "invalid_student_sender_refs": invalid_student_senders,
            },
        )
    )

    # 5. Requirement documents completeness & uniqueness
    dup_req_ids = sum(1 for v in req_id_counts.values() if v > 1)
    req_count_mismatch = len(requirement_docs) != expected_requirement_count
    req_errors = dup_req_ids + (1 if req_count_mismatch else 0)
    checks.append(
        AuditCheckResult(
            check_id="requirement_documents_complete",
            category="integrity",
            status="pass" if req_errors == 0 else "fail",
            message=(
                f"All {expected_requirement_count} requirement documents accounted for and unique."
                if req_errors == 0
                else (
                    f"Requirement doc check failed: found {len(requirement_docs)} "
                    f"(expected {expected_requirement_count}), {dup_req_ids} duplicate ID(s)."
                )
            ),
            count=req_errors,
            details={
                "found_count": len(requirement_docs),
                "expected_count": expected_requirement_count,
                "duplicate_requirement_ids": dup_req_ids,
                "doc_types": dict(sorted(Counter(r.doc_type for r in requirement_docs).items())),
            },
        )
    )

    # 6. Dev shortlist label integrity
    invalid_sl_req = sum(1 for r in dev_shortlist_labels if r.requirement_id not in req_id_set)
    invalid_sl_cand = sum(1 for r in dev_shortlist_labels if r.candidate_id not in cand_id_set)
    sl_pair_counts = Counter((r.requirement_id, r.candidate_id) for r in dev_shortlist_labels)
    dup_sl_pairs = sum(1 for v in sl_pair_counts.values() if v > 1)
    sl_rank_counts = Counter((r.requirement_id, r.rank) for r in dev_shortlist_labels)
    dup_sl_ranks = sum(1 for v in sl_rank_counts.values() if v > 1)

    ranks_by_req: dict[str, list[int]] = defaultdict(list)
    for row in dev_shortlist_labels:
        ranks_by_req[row.requirement_id].append(row.rank)
    non_contiguous_reqs = sum(
        1 for ranks in ranks_by_req.values() if sorted(ranks) != list(range(1, len(ranks) + 1))
    )
    sl_errors = (
        invalid_sl_req + invalid_sl_cand + dup_sl_pairs + dup_sl_ranks + non_contiguous_reqs
    )
    checks.append(
        AuditCheckResult(
            check_id="dev_shortlist_labels_integrity",
            category="integrity",
            status="pass" if sl_errors == 0 else "fail",
            message=(
                "All dev shortlist labels reference valid requirements/candidates with contiguous ranks."
                if sl_errors == 0
                else (
                    f"Shortlist label failure: {invalid_sl_req} invalid req ref(s), "
                    f"{invalid_sl_cand} invalid candidate ref(s), {dup_sl_pairs} duplicate pair(s), "
                    f"{dup_sl_ranks} duplicate rank(s), {non_contiguous_reqs} non-contiguous req(s)."
                )
            ),
            count=sl_errors,
            details={
                "total_rows": len(dev_shortlist_labels),
                "labeled_requirements_count": len(ranks_by_req),
                "counts_per_requirement": {
                    req: len(ranks) for req, ranks in sorted(ranks_by_req.items())
                },
                "invalid_req_refs": invalid_sl_req,
                "invalid_candidate_refs": invalid_sl_cand,
                "duplicate_pairs": dup_sl_pairs,
                "duplicate_ranks": dup_sl_ranks,
                "non_contiguous_rank_sets": non_contiguous_reqs,
            },
        )
    )

    # 7. Dev inbox label integrity
    msg_id_set = set(msg_id_counts)
    il_id_counts = Counter(r.message_id for r in dev_inbox_labels)
    dup_il_ids = sum(1 for v in il_id_counts.values() if v > 1)
    invalid_il_refs = sum(1 for r in dev_inbox_labels if r.message_id not in msg_id_set)
    il_errors = dup_il_ids + invalid_il_refs
    checks.append(
        AuditCheckResult(
            check_id="dev_inbox_labels_integrity",
            category="integrity",
            status="pass" if il_errors == 0 else "fail",
            message=(
                "All dev inbox labels are unique and reference valid inbox messages."
                if il_errors == 0
                else (
                    f"Inbox label failure: {dup_il_ids} duplicate ID(s), "
                    f"{invalid_il_refs} invalid message reference(s)."
                )
            ),
            count=il_errors,
            details={
                "total_rows": len(dev_inbox_labels),
                "duplicate_message_ids": dup_il_ids,
                "invalid_message_refs": invalid_il_refs,
                "category_distribution": dict(
                    sorted(Counter(r.category for r in dev_inbox_labels).items())
                ),
                "handoff_distribution": {
                    "true": sum(1 for r in dev_inbox_labels if r.handoff),
                    "false": sum(1 for r in dev_inbox_labels if not r.handoff),
                },
            },
        )
    )

    # 8. Parsing / malformed records check
    malformed_by_dataset = dict(sorted(Counter(m.dataset_name for m in malformed_records).items()))
    checks.append(
        AuditCheckResult(
            check_id="date_numeric_and_schema_parsing",
            category="integrity",
            status="pass" if len(malformed_records) == 0 else "fail",
            message=(
                "All dates, numeric fields, JSONL lines, and filenames parsed cleanly (0 malformed)."
                if len(malformed_records) == 0
                else f"Captured {len(malformed_records)} malformed record(s) (preserved, not dropped)."
            ),
            count=len(malformed_records),
            details={"malformed_by_dataset": malformed_by_dataset},
        )
    )

    # ---- Quality & Anomaly Checks (Warnings, expected messy data) ----
    empty_count = sum(1 for m in resume_metadata if m.is_empty)
    nearly_empty_count = sum(1 for m in resume_metadata if m.is_nearly_empty)
    missing_sections_count = sum(1 for m in resume_metadata if m.missing_standard_sections)
    invalid_utf8_count = sum(1 for m in resume_metadata if not m.encoding_valid)
    email_mismatch_count = sum(1 for m in resume_metadata if m.email_mismatch_with_form)
    email_shared_count = sum(1 for m in resume_metadata if m.email_shared_with_other_candidate)
    cgpa_mismatch_count = sum(1 for m in resume_metadata if m.cgpa_mismatch_with_form)
    malformed_link_count = sum(1 for m in resume_metadata if m.has_malformed_link)
    dup_link_cand_count = sum(1 for m in resume_metadata if m.has_duplicate_link)
    inj_resume_count = sum(1 for m in resume_metadata if m.prompt_injection_flagged)

    # Also scan inbox messages for prompt-injection patterns (counts only)
    inbox_inj_pattern_counts: Counter[str] = Counter()
    inbox_inj_count = 0
    for msg in inbox_messages:
        pats = detect_prompt_injections(f"{msg.subject}\n{msg.body}")
        if pats:
            inbox_inj_count += 1
            for pat in pats:
                inbox_inj_pattern_counts[pat] += 1

    # Duplicate form emails in candidates.csv
    form_email_counts = Counter(c.email.strip().lower() for c in candidates)
    dup_form_emails = sum(1 for v in form_email_counts.values() if v > 1)

    quality_specs = [
        (
            "empty_and_nearly_empty_resumes",
            empty_count + nearly_empty_count,
            f"Found {empty_count} empty and {nearly_empty_count} nearly-empty resume(s) "
            f"(< {NEARLY_EMPTY_CHAR_THRESHOLD} stripped chars).",
            {
                "empty_resumes": empty_count,
                "nearly_empty_resumes": nearly_empty_count,
                "missing_standard_sections": missing_sections_count,
                "invalid_utf8_encoding": invalid_utf8_count,
            },
        ),
        (
            "resume_form_email_mismatches",
            email_mismatch_count,
            f"Found {email_mismatch_count} resume(s) with email mismatch vs registration form "
            f"({len(shared_emails)} shared email(s) across {email_shared_count} candidate(s)).",
            {
                "email_mismatches_with_form": email_mismatch_count,
                "missing_email_on_resume": sum(
                    1 for m in resume_metadata if m.extracted_email_count == 0
                ),
                "shared_resume_emails_distinct": len(shared_emails),
                "candidates_sharing_resume_email": email_shared_count,
                "duplicate_form_emails": dup_form_emails,
            },
        ),
        (
            "resume_form_cgpa_mismatches",
            cgpa_mismatch_count,
            f"Found {cgpa_mismatch_count} resume(s) where stated CGPA differs from form CGPA "
            f"({cgpa_higher_on_resume} higher on resume, {cgpa_lower_on_resume} lower on resume).",
            {
                "cgpa_mismatches": cgpa_mismatch_count,
                "missing_cgpa_on_resume": sum(
                    1 for m in resume_metadata if m.cgpa_found_count == 0
                ),
                "resume_higher_than_form": cgpa_higher_on_resume,
                "resume_lower_than_form": cgpa_lower_on_resume,
                "min_abs_diff": round(min(cgpa_deltas), 4) if cgpa_deltas else None,
                "max_abs_diff": round(max(cgpa_deltas), 4) if cgpa_deltas else None,
                "mean_abs_diff": (
                    round(sum(cgpa_deltas) / len(cgpa_deltas), 4) if cgpa_deltas else None
                ),
            },
        ),
        (
            "malformed_and_duplicate_links",
            malformed_link_count + len(duplicate_links),
            f"Found {malformed_link_count} resume(s) with malformed link(s) and "
            f"{len(duplicate_links)} duplicate link(s) shared across {dup_link_cand_count} candidate(s).",
            {
                "resumes_with_malformed_links": malformed_link_count,
                "malformed_reasons": dict(sorted(malformed_link_reason_counts.items())),
                "resumes_missing_links": sum(
                    1
                    for m in resume_metadata
                    if m.extracted_link_count == 0 and not m.has_malformed_link
                ),
                "duplicate_links_distinct": len(duplicate_links),
                "candidates_sharing_links": dup_link_cand_count,
            },
        ),
        (
            "prompt_injection_flags",
            inj_resume_count + inbox_inj_count,
            f"Flagged {inj_resume_count} resume(s) and {inbox_inj_count} inbox message(s) "
            "containing prompt-injection patterns (data only, never followed).",
            {
                "flagged_resumes": inj_resume_count,
                "resume_patterns": dict(sorted(injection_pattern_counts.items())),
                "flagged_inbox_messages": inbox_inj_count,
                "inbox_patterns": dict(sorted(inbox_inj_pattern_counts.items())),
            },
        ),
    ]

    for check_id, count, message, details in quality_specs:
        checks.append(
            AuditCheckResult(
                check_id=check_id,
                category="data_quality",
                status="warning" if count > 0 else "pass",
                message=message if count > 0 else f"No issues detected for {check_id}.",
                count=count,
                details=details,
            )
        )

    warnings = [c for c in checks if c.status == "warning"]
    failures = [c for c in checks if c.status == "fail"]

    # Non-PII dataset distributions
    batch_dist = dict(sorted(Counter(str(c.batch) for c in candidates).items()))
    avail_dist = dict(sorted(Counter(c.available_from.isoformat() for c in candidates).items()))
    sprint_dist = dict(sorted(Counter(s.sprint for s in sprints).items()))
    channel_dist = dict(sorted(Counter(m.channel for m in inbox_messages).items()))
    from_type_dist = dict(sorted(Counter(m.from_type for m in inbox_messages).items()))
    cgpa_vals = [c.cgpa for c in candidates]
    sprint_scores = [s.score for s in sprints]

    anomalies: dict[str, Any] = {
        "resumes": {
            "empty_count": empty_count,
            "nearly_empty_count": nearly_empty_count,
            "missing_standard_sections_count": missing_sections_count,
            "invalid_utf8_count": invalid_utf8_count,
            "email_mismatch_with_form_count": email_mismatch_count,
            "missing_email_count": sum(
                1 for m in resume_metadata if m.extracted_email_count == 0
            ),
            "shared_resume_emails_distinct": len(shared_emails),
            "candidates_sharing_resume_email_count": email_shared_count,
            "cgpa_mismatch_with_form_count": cgpa_mismatch_count,
            "missing_cgpa_count": sum(1 for m in resume_metadata if m.cgpa_found_count == 0),
            "cgpa_resume_higher_than_form_count": cgpa_higher_on_resume,
            "cgpa_resume_lower_than_form_count": cgpa_lower_on_resume,
            "cgpa_abs_diff_stats": {
                "min": round(min(cgpa_deltas), 4) if cgpa_deltas else None,
                "max": round(max(cgpa_deltas), 4) if cgpa_deltas else None,
                "mean": (
                    round(sum(cgpa_deltas) / len(cgpa_deltas), 4) if cgpa_deltas else None
                ),
            },
            "malformed_link_resumes_count": malformed_link_count,
            "malformed_link_reasons": dict(sorted(malformed_link_reason_counts.items())),
            "duplicate_links_distinct": len(duplicate_links),
            "candidates_sharing_links_count": dup_link_cand_count,
            "prompt_injection_flagged_count": inj_resume_count,
            "prompt_injection_patterns": dict(sorted(injection_pattern_counts.items())),
        },
        "candidates_form": {
            "duplicate_form_emails_count": dup_form_emails,
            "batch_distribution": batch_dist,
            "available_from_distribution": avail_dist,
            "cgpa_min": min(cgpa_vals) if cgpa_vals else None,
            "cgpa_max": max(cgpa_vals) if cgpa_vals else None,
        },
        "sprints": {
            "sprint_distribution": sprint_dist,
            "score_min": min(sprint_scores) if sprint_scores else None,
            "score_max": max(sprint_scores) if sprint_scores else None,
            "candidates_without_sprint": len(cand_id_set - set(sprint_id_counts)),
        },
        "inbox": {
            "channel_distribution": channel_dist,
            "from_type_distribution": from_type_dist,
            "prompt_injection_flagged_count": inbox_inj_count,
            "prompt_injection_patterns": dict(sorted(inbox_inj_pattern_counts.items())),
        },
        "malformed_records": {
            "total": len(malformed_records),
            "by_dataset": malformed_by_dataset,
        },
    }

    fingerprint = compute_dataset_fingerprint(source_manifest)
    manifest_by_dataset = dict(
        sorted(Counter(item.dataset_name for item in source_manifest).items())
    )
    total_manifest_bytes = sum(item.byte_size for item in source_manifest)

    report = DataQualityAuditReport(
        schema_version=schema_version,
        dataset_fingerprint_sha256=fingerprint,
        dataset_counts={
            "candidates": len(candidates),
            "resumes": len(resume_metadata),
            "sprints": len(sprints),
            "inbox_messages": len(inbox_messages),
            "requirement_documents": len(requirement_docs),
            "dev_shortlist_labels": len(dev_shortlist_labels),
            "dev_inbox_labels": len(dev_inbox_labels),
            "source_files_hashed": len(source_manifest),
            "malformed_records": len(malformed_records),
        },
        source_manifest_summary={
            "total_files": len(source_manifest),
            "total_bytes": total_manifest_bytes,
            "files_by_dataset": manifest_by_dataset,
        },
        integrity_checks=checks,
        anomalies=anomalies,
        warnings=warnings,
        failures=failures,
        summary={
            "overall_status": "fail" if failures else ("pass_with_warnings" if warnings else "pass"),
            "total_checks": len(checks),
            "passed_checks": sum(1 for c in checks if c.status == "pass"),
            "warning_checks": len(warnings),
            "failed_checks": len(failures),
            "contains_pii": False,
        },
    )

    return resume_metadata, report
