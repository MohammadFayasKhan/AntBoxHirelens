# Resume Extraction Report (Phase 2)

> **Privacy Notice:** Strictly aggregate metrics only. No candidate names, emails, phone numbers, URLs, candidate IDs, or raw resume text are included.

## Run Metadata

- **Schema version:** `2.0.0`
- **Provider / model:** `mock` / `deterministic-rule-v1`
- **Prompt version:** `v1.0.0` (`3cdacfbc79bf...`)
- **Dataset fingerprint:** `5e071c89fa16cd970e2e1d61658ceb055c6d5e4b56a1b170189a694ffcce68d9`
- **Run key:** `78111515046ca97d...`
- **Statistically calibrated:** `False` (heuristic weighted scores only)
- **Contains PII:** `False`

## Extraction Totals & Status

| Metric | Value |
| --- | ---: |
| Profiles processed | 300 |
| LLM calls made | 294 |
| LLM calls skipped (unusable) | 6 |
| Skills extracted (total) | 2433 |
|: Demonstrated (projects/experience) | 1506 |
|: Listed only (Skills section) | 927 |
| Projects extracted | 1573 |
| Internships / experience entries | 86 |
| Links extracted | 296 |
| Routed to human review | 61 |
| Ready (no review trigger) | 239 |

**Status breakdown:** `{'extracted': 294, 'partial': 3, 'unusable': 3}`

## Evidence Span Validation

- **Total attached spans:** 6283
- **Exact unmodified slice verified:** 6283
- **Provider claims rejected:** 0
- **Exact-slice validation rate:** `100.0000%`

## Field Completeness

| Field | Resumes |
| --- | ---: |
| With skills | 294 |
| With demonstrated skills | 293 |
| With projects | 294 |
| With internships / experience | 86 |
| With links | 296 |
| With resume CGPA | 296 |
| With CGPA mismatch (using lower value) | 20 |

## Heuristic Confidence Summary (Not Calibrated)

- **Min / Median / Mean / Max:** 0.145 / 0.8911 / 0.8631 / 0.9125
- **Thresholds:** profile ≥ `0.7`, field ≥ `0.55`
- **Distribution:** `{'0.00-0.49': 3, '0.50-0.69': 7, '0.70-0.84': 38, '0.85-1.00': 252}`
- **Mean by field:** `{'skills': 0.8293, 'projects': 0.8375, 'internships': 0.84, 'links': 0.904, 'cgpa': 0.9267, 'contact_identity': 0.8742}`

## Human Review Queue Reasons (Profile Count)

- `candidate_name_mismatch`: 4
- `cgpa_mismatch`: 20
- `corrupted_resume_structure`: 3
- `email_mismatch`: 18
- `empty_resume`: 1
- `low_field_confidence:contact_identity`: 23
- `low_field_confidence:internships`: 3
- `low_field_confidence:links`: 3
- `low_field_confidence:projects`: 6
- `low_field_confidence:skills`: 6
- `low_overall_confidence`: 10
- `malformed_link`: 3
- `nearly_empty_resume`: 2
- `no_extractable_body_content`: 3
- `other_candidate_name_present`: 4
- `shared_email_template`: 28
- `shared_link_template`: 28

## Anomalies & Quality Flags Detected (Profile Count)

- `candidate_name_mismatch`: 4
- `cgpa_mismatch`: 20
- `corrupted_resume_structure`: 3
- `email_mismatch`: 18
- `empty_resume`: 1
- `malformed_link`: 3
- `missing_cgpa_on_resume`: 4
- `missing_email_on_resume`: 4
- `missing_links`: 1
- `nearly_empty_resume`: 2
- `no_extractable_body_content`: 3
- `other_candidate_name_present`: 4
- `prompt_injection_detected`: 6
- `shared_email_template`: 28
- `shared_link_template`: 28

## Privacy & Safety Controls

- **PII-redacted LLM calls:** 294 / 294
- **Headers/contact lines excluded from LLM prompts:** `True`
- **Prompt-injection lines excluded from LLM prompts:** `True`
- **Dev labels used during extraction:** `False`
- **Original source files modified:** `False`
