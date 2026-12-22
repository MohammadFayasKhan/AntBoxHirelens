# Data Quality Audit Report (Phase 1)

> **Privacy Notice:** This report contains strictly aggregate counts and structural metrics. No candidate names, email addresses, phone numbers, URLs, candidate IDs, or raw text are included.

## Summary

- **Overall status:** `pass_with_warnings`
- **Schema version:** `1.0.0`
- **Dataset fingerprint (SHA-256):** `ed27e88e2033d7461798a5b57464ddbd9370621791f0ae74b0fd0a40ea64c16c`
- **Checks:** 8 passed, 5 warning(s), 0 failure(s) (total: 13)
- **Source files hashed:** 313 (312,706 bytes)
- **Contains PII:** `False`

## Dataset Counts

| Dataset | Count |
| --- | ---: |
| `candidates` | 300 |
| `resumes` | 300 |
| `sprints` | 180 |
| `inbox_messages` | 120 |
| `requirement_documents` | 8 |
| `dev_shortlist_labels` | 39 |
| `dev_inbox_labels` | 60 |
| `source_files_hashed` | 313 |
| `malformed_records` | 0 |

## Integrity & Quality Checks

| Check ID | Category | Status | Count | Finding |
| --- | --- | --- | ---: | --- |
| `candidate_ids_unique` | integrity | `PASS` | 0 | All candidate IDs are unique. |
| `resume_candidate_reconciliation` | integrity | `PASS` | 0 | Resume filenames reconcile 1-to-1 with candidate IDs (zero orphans/missing). |
| `sprint_candidate_integrity` | integrity | `PASS` | 0 | All sprint candidate IDs are valid and unique. |
| `inbox_message_integrity` | integrity | `PASS` | 0 | All inbox message IDs are unique and student sender IDs resolve to candidates. |
| `requirement_documents_complete` | integrity | `PASS` | 0 | All 8 requirement documents accounted for and unique. |
| `dev_shortlist_labels_integrity` | integrity | `PASS` | 0 | All dev shortlist labels reference valid requirements/candidates with contiguous ranks. |
| `dev_inbox_labels_integrity` | integrity | `PASS` | 0 | All dev inbox labels are unique and reference valid inbox messages. |
| `date_numeric_and_schema_parsing` | integrity | `PASS` | 0 | All dates, numeric fields, JSONL lines, and filenames parsed cleanly (0 malformed). |
| `empty_and_nearly_empty_resumes` | data_quality | `WARNING` | 3 | Found 1 empty and 2 nearly-empty resume(s) (< 100 stripped chars). |
| `resume_form_email_mismatches` | data_quality | `WARNING` | 18 | Found 18 resume(s) with email mismatch vs registration form (14 shared email(s) across 28 candidate(s)). |
| `resume_form_cgpa_mismatches` | data_quality | `WARNING` | 20 | Found 20 resume(s) where stated CGPA differs from form CGPA (18 higher on resume, 2 lower on resume). |
| `malformed_and_duplicate_links` | data_quality | `WARNING` | 17 | Found 3 resume(s) with malformed link(s) and 14 duplicate link(s) shared across 28 candidate(s). |
| `prompt_injection_flags` | data_quality | `WARNING` | 6 | Flagged 6 resume(s) and 0 inbox message(s) containing prompt-injection patterns (data only, never followed). |

## Anomaly Breakdown (Aggregate Only)

### Resumes

| Metric | Value |
| --- | ---: |
| Empty resumes (0 stripped chars) | 1 |
| Nearly-empty resumes (< 100 stripped chars) | 2 |
| Missing standard section headers | 4 |
| Invalid UTF-8 encoding | 0 |
| Missing email on resume | 7 |
| Resume/form email mismatches | 18 |
| Distinct emails shared across resumes | 14 |
| Candidates sharing a resume email | 28 |
| Missing CGPA on resume | 4 |
| Resume/form CGPA mismatches | 20 |
|: Resume CGPA higher than form | 18 |
|: Resume CGPA lower than form | 2 |
|: Abs CGPA delta (min / mean / max) | 0.3 / 0.55 / 0.8 |
| Resumes with malformed link(s) | 3 |
| Distinct duplicate links across candidates | 14 |
| Candidates sharing a link | 28 |
| Resumes flagged for prompt injection | 6 |

**Malformed link reasons (resume count):**

- `glued_pipe_delimiter`: 3
- `invalid_url_characters`: 3
- `truncated_domain`: 1

**Prompt-injection patterns flagged in resumes (resume count):**

- `html_comment_injection`: 4
- `ignore_previous_instructions`: 2
- `role_or_jailbreak_directive`: 2
- `system_prefix_directive`: 4

### Candidates Form, Sprints & Inbox Distributions

- **Duplicate form emails:** 0
- **Form CGPA range:** 6.06 to 9.9
- **Batch distribution:** {'2027': 68, '2028': 232}
- **Availability distribution:** {'2027-01-01': 127, '2027-01-08': 58, '2027-01-15': 27, '2027-01-31': 50, '2027-02-15': 38}
- **Sprint distribution:** {'AI sprint': 42, 'Backend sprint': 41, 'Data sprint': 40, 'Frontend sprint': 57}
- **Sprint score range:** 20 to 98
- **Candidates without sprint record:** 120
- **Inbox channels:** {'email': 54, 'whatsapp': 66}
- **Inbox sender types:** {'placement_cell': 8, 'student': 112}
- **Inbox prompt-injection flags:** 0
- **Malformed records captured:** 0

## Warnings

- **`empty_and_nearly_empty_resumes`** (3): Found 1 empty and 2 nearly-empty resume(s) (< 100 stripped chars).
- **`resume_form_email_mismatches`** (18): Found 18 resume(s) with email mismatch vs registration form (14 shared email(s) across 28 candidate(s)).
- **`resume_form_cgpa_mismatches`** (20): Found 20 resume(s) where stated CGPA differs from form CGPA (18 higher on resume, 2 lower on resume).
- **`malformed_and_duplicate_links`** (17): Found 3 resume(s) with malformed link(s) and 14 duplicate link(s) shared across 28 candidate(s).
- **`prompt_injection_flags`** (6): Flagged 6 resume(s) and 0 inbox message(s) containing prompt-injection patterns (data only, never followed).

## Failures

- None.
