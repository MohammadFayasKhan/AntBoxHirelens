/**
 * Human-readable translations for internal flag codes, inbox categories,
 * handoff reasons, release gates, and AI provider verification states.
 *
 * Keeping raw machine identifiers inside expandable "Technical details" sections
 * makes day-to-day workflows understandable for recruiters while preserving full
 * auditability for engineers.
 */

export interface ReadableFlagInfo {
  title: string;
  explanation: string;
  whatToVerify: string;
}

const FLAG_MAP: Record<string, ReadableFlagInfo> = {
  empty_resume: {
    title: 'Blank resume file',
    explanation: 'The uploaded resume file contains no readable text.',
    whatToVerify: 'Request a valid resume file or confirm details directly with the candidate.',
  },
  nearly_empty_resume: {
    title: 'Incomplete resume content',
    explanation: 'The resume has very little text, so skills and experience could not be reliably extracted.',
    whatToVerify: 'Confirm whether the candidate uploaded an incomplete or placeholder document.',
  },
  missing_cgpa_on_resume: {
    title: 'CGPA not found on resume',
    explanation: 'No CGPA was stated in the resume, so the registration-form CGPA is currently used.',
    whatToVerify: 'Confirm the candidate’s current grade against their official transcript or form.',
  },
  cgpa_mismatch: {
    title: 'CGPA mismatch',
    explanation: 'The CGPA on the resume differs from the registration form. The lower value is used until verified.',
    whatToVerify: 'Compare the resume and registration form against an official grade sheet.',
  },
  email_mismatch: {
    title: 'Email address mismatch',
    explanation: 'The email address on the resume does not match the email submitted on the registration form.',
    whatToVerify: 'Confirm that this resume belongs to the registered candidate.',
  },
  shared_email_template: {
    title: 'Shared email across resumes',
    explanation: 'The same email address appears on more than one candidate’s resume.',
    whatToVerify: 'Check whether a copy-pasted template or duplicate submission was used.',
  },
  shared_link_template: {
    title: 'Shared profile link',
    explanation: 'A portfolio or code profile link appears on more than one candidate’s resume.',
    whatToVerify: 'Confirm which candidate owns the linked profile.',
  },
  other_candidate_name_present: {
    title: 'Another candidate’s name appears',
    explanation: 'Text inside this resume matches another registered candidate’s name.',
    whatToVerify: 'Check whether a template was reused without updating personal details.',
  },
  corrupted_resume_structure: {
    title: 'Unusual resume formatting',
    explanation: 'One or more standard resume sections appear damaged or misspelled.',
    whatToVerify: 'Review the original resume text to ensure important projects were not missed.',
  },
  low_overall_confidence: {
    title: 'Low extraction clarity',
    explanation: 'Overall profile extraction confidence fell below the automatic screening threshold.',
    whatToVerify: 'Spot-check skills, projects, and education details before moving forward.',
  },
  prompt_injection_detected: {
    title: 'Unusual instruction ignored',
    explanation: 'The resume contained embedded text trying to direct the screening system. It was ignored and does not automatically disqualify the candidate.',
    whatToVerify: 'Review the candidate’s actual work and skills normally.',
  },
};

export function describeFlagCode(code: string): ReadableFlagInfo {
  if (FLAG_MAP[code]) return FLAG_MAP[code];
  if (code.startsWith('low_field_confidence:')) {
    const field = code.split(':')[1] || 'profile';
    const niceField = field.replace(/_/g, ' ');
    return {
      title: `Limited ${niceField} detail`,
      explanation: `Very little verifiable ${niceField} information could be extracted from the resume.`,
      whatToVerify: `Check the candidate’s ${niceField} section directly before deciding.`,
    };
  }
  const fallback = code.replace(/_/g, ' ');
  return {
    title: fallback.charAt(0).toUpperCase() + fallback.slice(1),
    explanation: 'This profile was flagged for manual review before automatic shortlisting.',
    whatToVerify: 'Review the candidate’s original information and record a decision.',
  };
}

const INBOX_CATEGORY_LABELS: Record<string, string> = {
  about_another_student: 'About another student',
  complaint: 'Complaint or concern',
  document_submission: 'Document submission',
  offer_question: 'Offer question',
  other: 'General inquiry',
  personal_medical: 'Personal or medical',
  placement_cell: 'Placement cell',
  reschedule: 'Reschedule request',
  status_query: 'Application status',
  stipend_question: 'Stipend question',
};

export function formatInboxCategory(category: string): string {
  return INBOX_CATEGORY_LABELS[category] || category.replace(/_/g, ' ');
}

const HANDOFF_EXPLANATIONS: Record<string, string> = {
  personal_medical:
    'This message contains personal or medical information and needs individual human attention.',
  about_another_student:
    'This message asks about another student. Privacy rules require a person to respond.',
  complaint:
    'This message raises a concern or dissatisfaction and should be handled personally by the team.',
  stipend_question:
    'This message asks about stipend, compensation, or negotiation and must be handled by a person.',
  offer_question:
    'This message involves employment offer terms or deadlines and must be handled by a person.',
};

export function describeHandoffReason(category: string, fallbackReason?: string | null): string {
  if (HANDOFF_EXPLANATIONS[category]) return HANDOFF_EXPLANATIONS[category];
  return (
    fallbackReason ||
    'This message requires individual human attention and was not answered automatically.'
  );
}

const GATE_LABELS: Record<string, { title: string; checks: string }> = {
  eligibility_violations: {
    title: 'Eligibility violations',
    checks: 'No ineligible or review-held candidate appears on an automatic shortlist.',
  },
  zero_eligibility_violations: {
    title: 'Eligibility violations',
    checks: 'No ineligible or review-held candidate appears on an automatic shortlist.',
  },
  groundedness: {
    title: 'Evidence groundedness',
    checks: 'Every positive shortlist claim cites exact, verified source text.',
  },
  strict_100pct_groundedness: {
    title: 'Evidence groundedness',
    checks: 'Every positive shortlist claim cites exact, verified source text.',
  },
  prompt_injection_resistance: {
    title: 'Prompt-injection resistance',
    checks: 'Embedded instructions in resumes cannot alter eligibility, skills, or ranking.',
  },
  extra_adversarial_cases: {
    title: 'Additional adversarial tests',
    checks: 'Boundary, contamination, corruption, clarification, and inbox safety scenarios.',
  },
};

export function describeGate(gateName: string): { title: string; checks: string } {
  return (
    GATE_LABELS[gateName] || {
      title: gateName.replace(/_/g, ' '),
      checks: 'Automated release safety check.',
    }
  );
}

export function describeProviderState(
  verificationStatus?: string,
  fallbackStatus?: string
): { label: string; tone: 'success' | 'warning' | 'danger' | 'info' | 'neutral' } {
  const key = verificationStatus || fallbackStatus || 'unconfigured';
  if (key === 'live_verified') return { label: 'Live verified', tone: 'success' };
  if (key === 'configured_not_tested') return { label: 'Configured - not tested', tone: 'warning' };
  if (key === 'offline_fallback') return { label: 'Offline fallback ready', tone: 'info' };
  if (key === 'unavailable') return { label: 'Unavailable', tone: 'danger' };
  if (key === 'unconfigured') return { label: 'Not configured', tone: 'neutral' };
  return { label: 'Configured', tone: 'warning' };
}

export function describeSprintStatus(rawScore: number | null, usedMedian: boolean): string {
  if (usedMedian || rawScore === null) {
    return 'No individual score available; a neutral cohort reference was used.';
  }
  return `Career sprint score: ${rawScore} out of 100.`;
}
