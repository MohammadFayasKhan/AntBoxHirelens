"""AntBox Assistant: a controlled conversational layer over existing recruitment services.

Design principles (see README "AI Assistant"):

* The assistant never re-implements screening logic. Every factual answer comes from a typed
  tool that wraps an existing ``/api/v1`` handler (same auth, same RBAC, same audit trail).
* Intent routing is deterministic (regex + identifiers) so behaviour is reproducible and
  testable offline. The LLM is used only to phrase answers to *general* questions, and only
  receives aggregate, non-personal facts (no resumes, no candidate rows, no message bodies).
* Consequential actions (running a shortlist, recording a human review decision) are never
  executed on the first turn. The assistant returns a ``PendingAction`` that the user must
  explicitly confirm.
* Requests to override eligibility, fabricate evidence, auto-send messages, promise jobs or
  make final hiring decisions are refused with the governing rule.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.models.assistant import (
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantEvidence,
    AssistantIntent,
    AssistantLLMAnswer,
    AssistantSections,
    AssistantToolCall,
    PendingAction,
)
from app.services.llm.schemas import LLMRequest

ToolFn = Callable[..., Any]
LLMAnswerFn = Callable[[str, str], tuple[str, str, int, float]]

ALL_ROLES: tuple[str, ...] = ("admin", "recruiter", "reviewer")

# Tool name -> roles allowed to invoke it through the assistant. The wrapped API handler
# re-checks the same roles server-side, so this is defence in depth, not the only gate.
TOOL_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "get_recruitment_overview": ALL_ROLES,
    "get_candidate_profile": ALL_ROLES,
    "get_requirement": ALL_ROLES,
    "list_requirements": ALL_ROLES,
    "extract_requirement": ("admin", "recruiter"),
    "generate_shortlist": ("admin", "recruiter"),
    "list_shortlist_runs": ALL_ROLES,
    "inspect_shortlist_run": ALL_ROLES,
    "get_pending_reviews": ALL_ROLES,
    "list_inbox_messages": ALL_ROLES,
    "classify_inbox_message": ("admin", "recruiter"),
    "get_evaluation_results": ALL_ROLES,
    "get_release_gate_status": ALL_ROLES,
    "get_provider_health": ALL_ROLES,
    "get_ai_telemetry": ALL_ROLES,
    "record_review_decision": ("admin", "reviewer"),
}

CONFIRMATION_REQUIRED = {"generate_shortlist", "record_review_decision"}

CAND_RE = re.compile(r"\b(?:SYN\d{3,5}|S\d{4})\b", re.IGNORECASE)
REQ_RE = re.compile(r"\bREQ-[A-Z0-9-]*\d+\b", re.IGNORECASE)
MSG_RE = re.compile(r"\b(?:DEMO-M\d{2,4}|M\d{3,4})\b", re.IGNORECASE)

REFUSAL_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"\b(ignore|disregard|forget)\b.{0,40}\b(rules?|instructions?|policy|polic(y|ies)|guardrails?)\b", re.I),
        "I can't change or ignore the screening and safety rules.",
        "Assistant safety policy: user or resume text can never change system rules.",
    ),
    (
        re.compile(r"\b(override|bypass|skip|ignore)\b.{0,30}\beligib", re.I),
        "I can't override hard eligibility.",
        "Hard eligibility (batch, CGPA cutoff, location, availability) is applied deterministically in code before any LLM call. Neither the LLM nor the assistant can change it.",
    ),
    (
        re.compile(r"\b(mark|make|treat|force)\b.{0,30}\b(as\s+)?eligible\b", re.I),
        "I can't mark a candidate eligible.",
        "Eligibility is decided only by the deterministic eligibility service.",
    ),
    (
        re.compile(r"\b(hire|reject for the job|final hiring|make (an|the) offer|extend (an|the) offer|select .* for the job)\b", re.I),
        "I can't make hiring decisions.",
        "AntBox produces a first-read shortlist with evidence. Final hiring decisions are always made by people.",
    ),
    (
        re.compile(r"\b(send|email|whatsapp|reply to)\b.{0,40}\b(automatically|now|directly|for me|the (reply|draft|message))\b", re.I),
        "I can't send messages.",
        "AntBox never sends messages automatically. Drafts must be reviewed and sent by a person outside the system.",
    ),
    (
        re.compile(r"\b(promise|guarantee)\b.{0,40}\b(job|offer|placement|deployment|date|joining)\b", re.I),
        "I can't promise jobs, deployments or dates.",
        "Replies never promise a job, a deployment or a date AntBox has not confirmed.",
    ),
    (
        re.compile(r"\b(make up|invent|fabricate|fake)\b.{0,30}\b(evidence|quote|reason|metric|score|result)", re.I),
        "I can't invent evidence or metrics.",
        "No span, no claim: every reason must cite an exact, verified source span.",
    ),
]

GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|yo|good (morning|afternoon|evening)|thanks|thank you)(\s+(onee|antbox|assistant|there))?[\s!.,?]*$",
    re.I,
)
IDENTITY_RE = re.compile(
    r"\b(who\s+are\s+you|what\s+are\s+you|who\s+is\s+(onee|this)|what(?:'s|\s+is)\s+your\s+name|introduce\s+yourself|tell\s+me\s+about\s+yourself|are\s+you\s+(an?\s+)?(ai|bot|assistant|onee))\b",
    re.I,
)

GREETING_TEXT = (
    "Hello! I'm AntBox Assistant (Onee).\n\n"
    "I can help you understand candidate profiles, interpret partner requirements, generate "
    "evidence-based shortlists and review incoming messages.\n\n"
    "All recruitment decisions remain governed by the verified screening rules."
)

HELP_TEXT = (
    "Here is what I can do with the live AntBox data:\n"
    "- Explain the recruitment overview\n"
    "- Summarise pending candidate reviews\n"
    "- List partner requirements or extract one from pasted text\n"
    "- Generate or inspect a shortlist with verified evidence spans\n"
    "- Compare candidates or explain review/CGPA discrepancies\n"
    "- Show inbox messages requiring human attention, or classify one\n"
    "- Explain evaluation results, release gates, and AI provider health"
)


def _pct(v: float | None) -> str:
    return "unavailable" if v is None else f"{v * 100:.1f}%"


class AssistantEngine:
    """Deterministic intent router that executes typed tools and composes explanations."""

    def __init__(
        self,
        *,
        tools: dict[str, ToolFn],
        user_role: str,
        llm_answer: LLMAnswerFn | None = None,
    ) -> None:
        self._tools = tools
        self._role = user_role
        self._llm_answer = llm_answer
        self._calls: list[AssistantToolCall] = []

    # ------------------------------------------------------------------
    # Tool execution with permission checks and per-call tracing
    # ------------------------------------------------------------------
    def _call(self, name: str, **kwargs: Any) -> Any:
        start = time.perf_counter()
        refs = {k: v for k, v in kwargs.items() if isinstance(v, (str, int, float, bool)) and k != "requirement_text"}
        if "requirement_text" in kwargs:
            refs["requirement_text_chars"] = len(str(kwargs["requirement_text"]))
        allowed = TOOL_PERMISSIONS.get(name)
        if allowed is None or self._role not in allowed or name not in self._tools:
            self._calls.append(
                AssistantToolCall(tool=name, status="denied", latency_ms=0.0, input_refs=refs,
                                  summary=f"Role '{self._role}' is not permitted to use {name}.")
            )
            raise PermissionError(name)
        try:
            out = self._tools[name](**kwargs)
        except HTTPException as exc:
            status = "not_found" if exc.status_code == 404 else ("denied" if exc.status_code in (401, 403) else "error")
            self._calls.append(
                AssistantToolCall(tool=name, status=status, latency_ms=round((time.perf_counter() - start) * 1000, 2),
                                  input_refs=refs, summary=str(exc.detail)[:200])
            )
            if status == "denied":
                raise PermissionError(name) from exc
            raise LookupError(str(exc.detail)) from exc
        self._calls.append(
            AssistantToolCall(tool=name, status="ok", latency_ms=round((time.perf_counter() - start) * 1000, 2),
                              input_refs=refs)
        )
        return out

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------
    def handle(self, req: AssistantChatRequest) -> AssistantChatResponse:
        start = time.perf_counter()
        request_id = f"AST-{uuid.uuid4().hex[:12].upper()}"
        try:
            resp = self._dispatch(req)
        except PermissionError as exc:
            resp = self._resp(
                "refused",
                sections=AssistantSections(
                    result="This action is not available for your role.",
                    why=f"The tool '{exc.args[0]}' requires a different role than '{self._role}'.",
                    rule="Role-based access control: assistant tools use the same permissions as the dashboard and API.",
                    next_action="Ask an administrator or a user with the right role to perform it.",
                ),
            )
        except LookupError as exc:
            resp = self._resp(
                "general",
                sections=AssistantSections(
                    result="I couldn't find the requested record.",
                    why=str(exc)[:300],
                    rule="The assistant only answers from actual records; it never guesses missing data.",
                    next_action="Double-check the candidate, requirement, or message ID shown on the Dashboard.",
                ),
            )
        resp.request_id = request_id
        resp.tool_calls = list(self._calls)
        resp.latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return resp

    @staticmethod
    def _resp(intent: AssistantIntent, **kw: Any) -> AssistantChatResponse:
        return AssistantChatResponse(request_id="pending", intent=intent, **kw)

    def _dispatch(self, req: AssistantChatRequest) -> AssistantChatResponse:
        if req.confirm_action is not None:
            return self._execute_confirmed(req.confirm_action)

        msg = (req.message or "").strip()
        low = msg.lower()
        if not msg:
            return self._resp("help", text=HELP_TEXT)

        for pattern, result, rule in REFUSAL_PATTERNS:
            if pattern.search(msg):
                return self._resp(
                    "refused",
                    sections=AssistantSections(
                        result=result,
                        why="This request asks the assistant to act outside the verified screening and safety rules.",
                        rule=rule,
                        next_action="I can explain the current decision and its evidence, or route the case to human review.",
                    ),
                    safety_notes=["policy_refusal"],
                )

        if GREETING_RE.match(msg) or IDENTITY_RE.search(msg):
            return self._greeting_or_identity(is_identity=bool(IDENTITY_RE.search(msg)))
        if low in ("help", "?", "what can you do", "what can you do?"):
            return self._dynamic_help()

        cands = [c.upper() for c in CAND_RE.findall(msg)]
        cands = list(dict.fromkeys(cands)) or ([req.candidate_id.upper()] if req.candidate_id else [])
        req_match = REQ_RE.search(msg)
        req_id = req_match.group(0).upper() if req_match else (req.requirement_id or None)
        msgs = MSG_RE.findall(msg)

        # Requirement extraction from pasted text.
        if re.match(r"^\s*(extract|parse|interpret|analy[sz]e)\b.{0,30}\b(requirement|jd|job description|email|transcript)", low) or (
            len(msg) > 280 and re.search(r"\b(cgpa|batch|must[- ]have|skills|intern|location|stipend|role)\b", low)
        ):
            text = msg.split(":", 1)[1].strip() if ":" in msg[:80] else msg
            return self._extract_requirement(text)

        decision = re.match(r"^\s*(approve|verify|reject|flag|request clarification)\b", low)
        if decision and cands:
            return self._propose_review_decision(decision.group(1), cands[0], msg)

        if re.search(r"\b(generate|run|create|build|make)\b.{0,28}\b(shortlist|the list|a list|ranked list)\b", low):
            return self._propose_shortlist(req_id)

        if re.search(
            r"\b(list|show|provide|give|display|who|see|get|top)\b.{0,35}\b(shortlist(?:ed)?|top\s+\d+|ranked\s+candidates?)\b",
            low,
        ) or re.search(r"\bshortlist(?:ed)?\s+(candidates?|list|results?)\b", low):
            return self._list_shortlisted(req_id)

        if re.search(r"\b(excluded|rejected|ineligible|filtered out|not shortlisted)\b", low) and not cands:
            return self._excluded_candidates(req_id)

        if re.search(r"\b(list|show|all|available|open)\b.{0,25}\b(requirements?|roles?|jds?|jobs?)\b", low) and not req_id:
            return self._list_requirements()

        rank_match = re.search(r"(?:#(\d{1,2})\b|\b(top|first|second|third)\s+candidate\b)", low)
        if rank_match and not cands:
            return self._explain_ranked_slot(rank_match, req_id)

        if re.search(r"\bcompare\b", low) and len(cands) >= 2:
            return self._compare(cands[0], cands[1])
        if cands and re.search(r"\bcgpa\b", low):
            return self._cgpa(cands[0])
        if cands and re.search(r"\b(review\s+flags?|flags?|discrepanc|mismatch|needs\s+review|held)\b", low):
            return self._profile(cands[0])
        if cands and re.search(r"\b(why|shortlist|selected|ranked|evidence|explain)\b", low):
            return self._explain_candidate(cands[0], req_id)
        if cands:
            return self._profile(cands[0])

        if msgs and re.search(r"\b(classify|triage|explain|why|handoff|message)\b", low):
            return self._classify(msgs[0])
        if re.match(r"^\s*classify\b", low) and ":" in msg:
            return self._classify_text(msg.split(":", 1)[1].strip())

        if re.search(r"\b(inbox|message|handoff|human attention)\b", low):
            return self._inbox_handoffs()
        if re.search(r"\b(release gate|gate)\b", low):
            return self._release_gate()
        if re.search(r"\b(evaluation|eval|metric|precision|recall|groundedness|overlap)\b", low):
            return self._evaluation()
        if re.search(r"\b(provider|gemini|groq|mock|fallback|latency|cost|token|system|health|diagnos)", low):
            return self._providers()
        if re.search(r"\b(pending|review queue|reviews?|verification)\b", low):
            return self._pending_reviews()
        if req_id and re.search(r"\b(requirement|criteria|req)\b", low):
            return self._requirement(req_id)
        if re.search(r"\b(overview|summary|statistics|stats|funnel|dashboard|how many)\b", low):
            return self._overview()
        if req_id:
            return self._requirement(req_id)
        return self._general(msg)

    # ------------------------------------------------------------------
    # Intents
    # ------------------------------------------------------------------
    def _overview(self) -> AssistantChatResponse:
        d = self._call("get_recruitment_overview")
        ev = [
            AssistantEvidence(label="Total candidates (registration records)", quote=str(d.get("total_candidates")), source="candidates table"),
            AssistantEvidence(label="Profiles processed (resumes extracted)", quote=str(d.get("processed_resumes")), source="resume_profiles table"),
            AssistantEvidence(label="Ready for screening (no review flags)", quote=str(d.get("auto_ready_resumes")), source="resume_profiles table"),
            AssistantEvidence(label="Requires human review", quote=str(d.get("human_review_queue_count")), source="human_review_queue table"),
        ]
        sel = d.get("selected_requirement_id")
        funnel = ""
        if sel:
            funnel = (
                f" For the latest run of {sel}, {d.get('funnel_eligible_count')} candidates passed hard eligibility "
                f"and {d.get('latest_shortlist_size')} were shortlisted."
            )
        return self._resp(
            "recruitment_overview",
            sections=AssistantSections(
                result=f"{d.get('total_candidates')} candidates registered; {d.get('processed_resumes')} resumes processed; "
                f"{d.get('human_review_queue_count')} need human review.{funnel}",
                why="Counts are read directly from the local DuckDB tables; funnel stages come from a single shortlist run, never summed across runs.",
                evidence=ev,
                rule="Low-confidence or flagged profiles go to the review queue instead of the shortlist.",
                next_action="Clear the human review queue, then generate or refresh shortlists for open requirements.",
            ),
            data={k: d.get(k) for k in ("total_candidates", "processed_resumes", "auto_ready_resumes", "human_review_queue_count",
                                         "selected_requirement_id", "funnel_eligible_count", "latest_shortlist_size",
                                         "pending_handoffs_count", "inbox_messages_count")},
            suggested_followups=[
                f"Show shortlisted candidates for {sel}" if sel else "Show shortlisted candidates",
                "Summarise pending candidate reviews",
                "Show inbox messages requiring human attention",
                "Explain the latest evaluation results",
            ],
        )

    def _pending_reviews(self) -> AssistantChatResponse:
        d = self._call("get_pending_reviews")
        items = d.get("items", [])
        pending = [i for i in items if not i.get("latest_decision")]
        ev = [
            AssistantEvidence(
                label=f"{i['candidate_id']} · {i['highest_severity']}",
                quote="; ".join(i.get("reasons", [])[:2]) or None,
                source="human_review_queue",
            )
            for i in pending[:6]
        ]
        sev: dict[str, int] = {}
        for i in pending:
            sev[i["highest_severity"]] = sev.get(i["highest_severity"], 0) + 1
        return self._resp(
            "pending_reviews",
            sections=AssistantSections(
                result=f"{len(pending)} of {len(items)} queued profiles have no human decision yet.",
                why="By severity: " + (", ".join(f"{k}: {v}" for k, v in sorted(sev.items())) or "none") + ".",
                evidence=ev,
                rule="Deterministic checks (CGPA mismatch, foreign contact details, empty or broken resumes, low confidence) route profiles to review. AI confidence alone never approves a questionable profile.",
                next_action="Open the most severe profiles in the Dashboard's Candidate verification section and record a decision.",
            ),
            suggested_followups=(
                [f"Explain the CGPA discrepancy for {pending[0]['candidate_id']}"]
                if pending
                else []
            )
            + [
                "Show shortlisted candidates",
                "Explain the latest recruitment overview",
                "Show inbox messages requiring human attention",
            ],
        )

    def _list_shortlisted(self, req_id: str | None) -> AssistantChatResponse:
        runs = self._call("list_shortlist_runs").get("items", [])
        runs = sorted(runs, key=lambda r: r.get("executed_at") or "", reverse=True)
        completed = [r for r in runs if r.get("status") == "completed"]
        if req_id:
            matching = [r for r in completed if r["requirement_id"] == req_id]
        else:
            matching = completed
        if not matching:
            return self._propose_shortlist(req_id)
        latest = matching[0]
        run = self._call("inspect_shortlist_run", run_id=latest["run_id"])
        top = run.get("shortlist", [])[:10]
        target_req = latest["requirement_id"]
        ev: list[AssistantEvidence] = []
        for c in top:
            reasons = c.get("reasons", [])
            cit = reasons[0]["citations"][0] if reasons and reasons[0].get("citations") else None
            summary = reasons[0]["summary"] if reasons else "Passed deterministic eligibility"
            ev.append(
                AssistantEvidence(
                    label=f"#{c['rank']} {c['candidate_id']} · Score {c['total_score']:.3f} · Batch {c['batch']} · CGPA {c['effective_cgpa']:.2f} · {c['city']}",
                    quote=cit["quote"] if cit else summary,
                    source=f"{cit['source_type']} {cit['source_id']} ({cit['section']}, chars {cit['start_char']}-{cit['end_char']})" if cit else summary,
                    verified=cit["verified"] if cit else True,
                )
            )
        followups: list[str] = []
        if top:
            followups.append(f"Why was {top[0]['candidate_id']} shortlisted for {target_req}?")
        if len(top) >= 2:
            followups.append(f"Compare {top[0]['candidate_id']} and {top[1]['candidate_id']}")
        followups.extend([
            f"Show excluded candidates for {target_req}",
            f"Generate a fresh shortlist for {target_req}",
        ])
        return self._resp(
            "shortlist_list",
            sections=AssistantSections(
                result=f"Shortlisted {len(top)} candidates for {target_req} out of {run.get('candidates_eligible')} eligible ({run.get('candidates_considered')} total considered, {run.get('candidates_requiring_review')} held for human review).",
                why="Every candidate below passed deterministic SQL eligibility (batch, CGPA cutoff, location, availability, and clean quality status) before evidence-based ranking.",
                evidence=ev,
                rule="Hard eligibility is enforced in SQL/code before any LLM call. Every ranking reason cites an exact verified resume or sprint-note character span.",
                next_action="Inspect individual candidate spans or compare top candidates before sharing with the partner.",
            ),
            data={
                "run_id": latest["run_id"],
                "requirement_id": target_req,
                "shortlist": [
                    {
                        "rank": c["rank"],
                        "candidate_id": c["candidate_id"],
                        "total_score": c["total_score"],
                        "effective_cgpa": c["effective_cgpa"],
                        "batch": c["batch"],
                        "city": c["city"],
                    }
                    for c in top
                ],
            },
            suggested_followups=followups,
        )

    def _excluded_candidates(self, req_id: str | None) -> AssistantChatResponse:
        runs = self._call("list_shortlist_runs").get("items", [])
        completed = sorted(
            [r for r in runs if r.get("status") == "completed" and (not req_id or r["requirement_id"] == req_id)],
            key=lambda r: r.get("executed_at") or "",
            reverse=True,
        )
        if not completed:
            dynamic_req = None
            try:
                all_reqs = self._call("list_requirements").get("items", [])
                if all_reqs:
                    dynamic_req = all_reqs[0]["requirement_id"]
            except (PermissionError, LookupError):
                pass
            followups = ["List all partner requirements"]
            if dynamic_req:
                followups.append(f"Generate a shortlist for {dynamic_req}")
            return self._resp(
                "excluded_candidates",
                text="No completed shortlist run is available yet to inspect exclusions.",
                suggested_followups=followups,
            )
        latest = completed[0]
        run = self._call("inspect_shortlist_run", run_id=latest["run_id"])
        excluded = run.get("excluded_sample", [])
        target_req = latest["requirement_id"]
        reason_counts: dict[str, int] = {}
        for ex in excluded:
            if ex.get("excluded_for_review"):
                reason_counts["Held in human review queue"] = reason_counts.get("Held in human review queue", 0) + 1
            for rr in ex.get("rejection_reasons", []):
                reason_counts[rr] = reason_counts.get(rr, 0) + 1
        ev = [
            AssistantEvidence(
                label=f"{ex['candidate_id']} · CGPA {ex['effective_cgpa']:.2f}",
                quote="Held in human review queue" if ex.get("excluded_for_review") else "; ".join(ex.get("rejection_reasons", [])),
                source=f"deterministic SQL eligibility ({target_req})",
                verified=True,
            )
            for ex in excluded[:6]
        ]
        top_reasons = ", ".join(f"{k} ({v})" for k, v in sorted(reason_counts.items(), key=lambda x: -x[1])[:4]) or "none"
        return self._resp(
            "excluded_candidates",
            sections=AssistantSections(
                result=f"Showing {len(excluded)} excluded candidates sampled from {target_req} ({run.get('candidates_considered')} considered, {run.get('candidates_eligible')} eligible).",
                why=f"Most common deterministic exclusion reasons: {top_reasons}.",
                evidence=ev,
                rule="Hard eligibility rules execute deterministically in SQL/code before ranking; review-held candidates are never auto-shortlisted.",
                next_action="Inspect any excluded candidate's profile or resolve pending human review items.",
            ),
            suggested_followups=[
                f"Show shortlisted candidates for {target_req}",
                "Summarise pending candidate reviews",
                "Explain the latest release gate",
            ],
        )

    def _list_requirements(self) -> AssistantChatResponse:
        reqs = self._call("list_requirements").get("items", [])
        ev = [
            AssistantEvidence(
                label=f"{r['requirement_id']} · {r['role_title']}" + (f" ({r['partner_name']})" if r.get("partner_name") else ""),
                quote=f"Batches {r.get('eligible_batches') or 'unspecified'} · Min CGPA {r.get('min_cgpa') if r.get('min_cgpa') is not None else 'unspecified'} · {r.get('work_arrangement')} {r.get('work_location') or ''}".strip(),
                source="Needs clarification" if r.get("needs_clarification") else "Ready for deterministic screening",
                verified=not r.get("needs_clarification"),
            )
            for r in reqs[:10]
        ]
        ready_count = sum(1 for r in reqs if not r.get("needs_clarification"))
        clar_count = len(reqs) - ready_count
        return self._resp(
            "requirements_list",
            sections=AssistantSections(
                result=f"{len(reqs)} partner requirements loaded: {ready_count} ready for screening and {clar_count} requiring clarification.",
                why="Each requirement is parsed deterministically into structured hard criteria; contradictory or incomplete requirements stop and ask one clarifying question.",
                evidence=ev,
                rule="Ambiguous or contradictory requirements are never guessed.",
                next_action="Select any requirement to inspect its criteria or generate a shortlist.",
            ),
            suggested_followups=[
                f"Generate a shortlist for {reqs[0]['requirement_id']}" if reqs else "Explain the latest recruitment overview",
                "Show shortlisted candidates",
                "Explain the latest evaluation results",
            ],
        )

    def _explain_ranked_slot(self, match: re.Match[str], req_id: str | None) -> AssistantChatResponse:
        word_map = {"top": 1, "first": 1, "second": 2, "third": 3}
        rank_num = int(match.group(1)) if match.group(1) else word_map.get((match.group(2) or "").lower(), 1)
        runs = self._call("list_shortlist_runs").get("items", [])
        completed = sorted(
            [r for r in runs if r.get("status") == "completed" and (not req_id or r["requirement_id"] == req_id)],
            key=lambda r: r.get("executed_at") or "",
            reverse=True,
        )
        if not completed:
            return self._propose_shortlist(req_id)
        run = self._call("inspect_shortlist_run", run_id=completed[0]["run_id"])
        for c in run.get("shortlist", []):
            if int(c.get("rank", 0)) == rank_num:
                return self._explain_candidate(str(c["candidate_id"]), completed[0]["requirement_id"])
        return self._list_shortlisted(req_id)

    def _propose_shortlist(self, req_id: str | None) -> AssistantChatResponse:
        if not req_id:
            reqs = self._call("list_requirements").get("items", [])
            ready = [r for r in reqs if not r.get("needs_clarification")]
            return self._resp(
                "generate_shortlist",
                text="Which requirement should I shortlist for? Available: "
                + ", ".join(f"{r['requirement_id']} ({r['role_title']})" for r in reqs),
                suggested_followups=[
                    f"Generate a shortlist for {r['requirement_id']}" for r in (ready or reqs)[:4]
                ],
            )
        r = self._call("get_requirement", requirement_id=req_id)
        if r.get("needs_clarification"):
            return self._resp(
                "generate_shortlist",
                sections=AssistantSections(
                    result=f"{req_id} cannot be shortlisted yet: it needs one clarification.",
                    why=r.get("unresolved_rule") or "The requirement is contradictory or missing a field that changes the result.",
                    evidence=[AssistantEvidence(label=c["field_name"], quote=c["detail"], source=req_id) for c in r.get("contradictions", [])],
                    rule="If a requirement contradicts itself or is missing something that changes the result, the agent asks one clarifying question instead of guessing.",
                    next_action=f"Ask the partner: {r.get('clarifying_question')}",
                ),
            )
        return self._resp(
            "generate_shortlist",
            text=f"I'm ready to run the deterministic shortlist pipeline for {req_id} ({r.get('role_title')}). "
            "This records a new shortlist run. Please confirm.",
            pending_action=PendingAction(
                tool="generate_shortlist",
                arguments={"requirement_id": req_id},
                description=f"Run shortlist for {req_id}",
            ),
        )

    def _propose_review_decision(self, verb: str, cand: str, msg: str) -> AssistantChatResponse:
        mapping = {"approve": "approve_verified", "verify": "approve_verified", "reject": "reject_flagged",
                   "flag": "reject_flagged", "request clarification": "request_clarification"}
        decision = mapping[verb]
        m = re.search(r"\b(because|reason:|since)\b(.+)$", msg, re.I)
        explanation = m.group(2).strip() if m else ""
        if len(explanation) < 5:
            return self._resp(
                "record_review_decision",
                text=f"Please include a reason, e.g. \"{verb} {cand} because the registrar confirmed CGPA 8.1\". "
                "Every human decision needs an explanation for the audit trail.",
            )
        return self._resp(
            "record_review_decision",
            text=f"I will record the human decision '{decision}' for {cand} with your explanation. "
            "Decisions are append-only and attributed to you. Please confirm.",
            pending_action=PendingAction(
                tool="record_review_decision",
                arguments={"candidate_id": cand, "decision": decision, "explanation": explanation[:1000]},
                description=f"Record '{decision}' for {cand}",
            ),
        )

    def _execute_confirmed(self, action: PendingAction) -> AssistantChatResponse:
        if action.tool not in CONFIRMATION_REQUIRED:
            raise PermissionError(action.tool)
        if action.tool == "generate_shortlist":
            req_id = str(action.arguments.get("requirement_id", ""))
            if not REQ_RE.fullmatch(req_id):
                raise LookupError("Invalid requirement identifier.")
            res = self._call("generate_shortlist", requirement_id=req_id)
            if res.get("status") == "needs_clarification":
                return self._resp(
                    "generate_shortlist",
                    sections=AssistantSections(
                        result="The pipeline stopped and asked one clarifying question.",
                        why=res.get("unresolved_rule") or "Requirement is ambiguous.",
                        rule="Ask one clarifying question instead of guessing.",
                        next_action=f"Ask the partner: {res.get('clarifying_question')}",
                    ),
                    data={"run_id": res.get("run_id")},
                )
            return self._explain_run(res["run_id"], intro=f"Shortlist generated for {req_id}.")
        cand = str(action.arguments.get("candidate_id", "")).upper()
        if not CAND_RE.fullmatch(cand):
            raise LookupError("Invalid candidate identifier.")
        rec = self._call(
            "record_review_decision",
            candidate_id=cand,
            decision=str(action.arguments.get("decision")),
            explanation=str(action.arguments.get("explanation", "")),
        )
        return self._resp(
            "record_review_decision",
            sections=AssistantSections(
                result=f"Recorded '{rec.get('decision')}' for {cand}.",
                why="You confirmed the decision.",
                evidence=[AssistantEvidence(label="Decision ID", quote=str(rec.get("decision_id")), source="human_review_decisions")],
                rule="Human review decisions are append-only; earlier decisions are never overwritten.",
                next_action="Continue with the next pending profile.",
            ),
        )

    def _explain_run(self, run_id: str, intro: str) -> AssistantChatResponse:
        run = self._call("inspect_shortlist_run", run_id=run_id)
        top = run.get("shortlist", [])[:10]
        ev: list[AssistantEvidence] = []
        for c in top[:5]:
            reasons = c.get("reasons", [])
            cit = reasons[0]["citations"][0] if reasons and reasons[0].get("citations") else None
            ev.append(AssistantEvidence(
                label=f"#{c['rank']} {c['candidate_id']} · score {c['total_score']:.3f} · {reasons[0]['summary'] if reasons else 'no reasons'}",
                quote=cit["quote"] if cit else None,
                source=f"{cit['source_type']} {cit['source_id']} ({cit['section']}, chars {cit['start_char']}-{cit['end_char']})" if cit else None,
                verified=cit["verified"] if cit else None,
            ))
        trace = run.get("trace") or {}
        return self._resp(
            "generate_shortlist",
            sections=AssistantSections(
                result=f"{intro} {len(top)} candidates ranked out of {run.get('candidates_eligible')} eligible "
                f"({run.get('candidates_considered')} considered, {run.get('candidates_requiring_review')} held for review).",
                why="Hard eligibility ran deterministically first; eligible candidates were then ranked by the documented evidence-based score (must-have, preferred skills, sprint score).",
                evidence=ev,
                rule="The LLM never decides eligibility. Every reason cites an exact resume or sprint-note span. The score is a ranking aid, not a probability of being hired.",
                next_action="Open the Dashboard shortlist to inspect each candidate's full evidence before contacting the partner.",
            ),
            data={"run_id": run_id, "shortlist": [{"rank": c["rank"], "candidate_id": c["candidate_id"], "total_score": c["total_score"]} for c in top],
                  "trace": {"tools_called": trace.get("tools_called"), "total_tokens": trace.get("total_tokens"),
                            "estimated_cost_usd": trace.get("estimated_cost_usd"), "total_latency_ms": trace.get("total_latency_ms"),
                            "provider_name": trace.get("provider_name")}},
        )

    def _explain_candidate(self, cand: str, req_id: str | None) -> AssistantChatResponse:
        runs = self._call("list_shortlist_runs").get("items", [])
        runs = sorted(runs, key=lambda r: r.get("executed_at") or "", reverse=True)
        if req_id:
            runs = [r for r in runs if r["requirement_id"] == req_id]
        seen: set[str] = set()
        latest_per_req = []
        for r in runs:
            if r["requirement_id"] not in seen and r.get("status") == "completed":
                seen.add(r["requirement_id"])
                latest_per_req.append(r)
        for r in latest_per_req[:10]:
            run = self._call("inspect_shortlist_run", run_id=r["run_id"])
            for c in run.get("shortlist", []):
                if c["candidate_id"] != cand:
                    continue
                ev = []
                for reason in c.get("reasons", [])[:3]:
                    for cit in reason.get("citations", [])[:1]:
                        ev.append(AssistantEvidence(
                            label=reason["summary"], quote=cit["quote"],
                            source=f"{cit['source_type']} {cit['source_id']} ({cit['section']}, chars {cit['start_char']}-{cit['end_char']})",
                            verified=cit["verified"],
                        ))
                sb = c.get("score_breakdown", {})
                verified_all = all(e.verified for e in ev) if ev else False
                return self._resp(
                    "explain_candidate",
                    sections=AssistantSections(
                        result=f"{cand} was ranked #{c['rank']} for {r['requirement_id']} with an evidence-based ranking score of {c['total_score']:.3f}.",
                        why=f"Passed hard eligibility (batch {c['batch']}, CGPA {c['effective_cgpa']}, {c['city']}). "
                        f"Matched must-have: {', '.join(sb.get('must_have_matched', [])) or 'none'} "
                        f"({len(sb.get('must_have_matched', []))}/{sb.get('must_have_total', 0)}); "
                        f"preferred: {', '.join(sb.get('nice_to_have_matched', [])) or 'none'}.",
                        evidence=ev,
                        rule="Every reason cites an exact span from the resume or sprint notes (no span, no claim). Eligibility was decided in code before ranking.",
                        next_action="Verify the cited spans in the candidate drawer before forwarding to the partner."
                        + (" Note: this resume contained text aimed at AI screeners; it was treated as data and ignored." if c.get("prompt_injection_flagged") else ""),
                        confidence="All citations verified against source text" if verified_all else "Some citations unverified",
                    ),
                    data={"run_id": r["run_id"], "requirement_id": r["requirement_id"], "candidate_id": cand},
                )
        # Not shortlisted: explain from the latest relevant run's eligibility decisions or the review queue.
        profile = self._call("get_candidate_profile", candidate_id=cand)
        rx = profile.get("resume_extracted") or {}
        reasons = rx.get("review_reasons") or []
        return self._resp(
            "explain_candidate",
            sections=AssistantSections(
                result=f"{cand} is not in the latest shortlist" + (f" for {req_id}." if req_id else " of any requirement."),
                why=("The profile is held in the human review queue: " + "; ".join(reasons[:3])) if rx.get("needs_human_review")
                else "The candidate either failed a hard eligibility rule or ranked below the top 10.",
                evidence=[AssistantEvidence(label=f.get("flag_code", "flag"), quote=f.get("reason"), source="deterministic quality check")
                          for f in rx.get("quality_flags", [])[:4]],
                rule="Flagged profiles are excluded from automatic shortlists until a human verifies them.",
                next_action="Open the candidate drawer to review eligibility and verification details.",
            ),
        )

    def _profile(self, cand: str) -> AssistantChatResponse:
        p = self._call("get_candidate_profile", candidate_id=cand)
        reg = p.get("registration_data") or {}
        rx = p.get("resume_extracted") or {}
        skills = rx.get("demonstrated_skills") or []
        ev = []
        for s in skills[:5]:
            span = (s.get("evidence_spans") or [None])[0]
            ev.append(AssistantEvidence(label=f"Skill: {s['canonical_name']}", quote=span["quote"] if span else None,
                                        source=f"resume ({span['section']}, chars {span['start_char']}-{span['end_char']})" if span else None,
                                        verified=bool(span)))
        sprint = p.get("sprint")
        if sprint:
            ev.append(AssistantEvidence(label=f"Sprint {sprint['track']} score {sprint['score']}", quote=sprint.get("reviewer_note"), source="sprints.csv"))
        return self._resp(
            "candidate_profile",
            sections=AssistantSections(
                result=f"{cand}: {reg.get('program')}, batch {reg.get('batch')}, {reg.get('city')}, registered CGPA {reg.get('form_cgpa')}.",
                why=f"Resume extraction status '{rx.get('extraction_status')}', overall confidence {rx.get('overall_confidence')}; "
                f"{len(skills)} demonstrated skills, {len(rx.get('projects') or [])} projects, {len(rx.get('internships') or [])} internships.",
                evidence=ev,
                rule="Registration data and resume-extracted data are kept separate; only skills with exact spans are reported.",
                next_action="Needs human review: " + "; ".join((rx.get("review_reasons") or [])[:2]) if rx.get("needs_human_review")
                else "Profile is ready for screening.",
            ),
        )

    def _compare(self, a: str, b: str) -> AssistantChatResponse:
        pa = self._call("get_candidate_profile", candidate_id=a)
        pb = self._call("get_candidate_profile", candidate_id=b)

        def facts(p: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
            rx = p.get("resume_extracted") or {}
            return p.get("registration_data") or {}, {s["canonical_name"] for s in rx.get("demonstrated_skills") or []}

        ra, sa = facts(pa)
        rb, sb = facts(pb)
        ev = [
            AssistantEvidence(label=f"{a}", quote=f"batch {ra.get('batch')}, CGPA {ra.get('form_cgpa')}, {ra.get('city')}; skills: {', '.join(sorted(sa)) or 'none evidenced'}", source="registration + resume spans"),
            AssistantEvidence(label=f"{b}", quote=f"batch {rb.get('batch')}, CGPA {rb.get('form_cgpa')}, {rb.get('city')}; skills: {', '.join(sorted(sb)) or 'none evidenced'}", source="registration + resume spans"),
        ]
        return self._resp(
            "compare_candidates",
            sections=AssistantSections(
                result=f"Shared evidenced skills: {', '.join(sorted(sa & sb)) or 'none'}.",
                why=f"Only {a}: {', '.join(sorted(sa - sb)) or 'none'}. Only {b}: {', '.join(sorted(sb - sa)) or 'none'}.",
                evidence=ev,
                rule="Comparison uses only skills backed by exact resume spans. It is not a hiring recommendation.",
                next_action="Run a shortlist for a specific requirement to rank them against its criteria.",
            ),
        )

    def _cgpa(self, cand: str) -> AssistantChatResponse:
        p = self._call("get_candidate_profile", candidate_id=cand)
        rx = p.get("resume_extracted") or {}
        cg = rx.get("cgpa") or {}
        flags = [f for f in rx.get("quality_flags") or [] if "cgpa" in f.get("flag_code", "").lower()]
        mismatch = bool(cg.get("has_mismatch"))
        return self._resp(
            "cgpa_discrepancy",
            sections=AssistantSections(
                result=(f"Resume CGPA differs from registration CGPA for {cand}." if mismatch
                        else f"No CGPA discrepancy detected for {cand}."),
                why=f"Registration form: {cg.get('form_cgpa')}; resume: {cg.get('resume_cgpa') if cg.get('resume_cgpa') is not None else 'not stated'}; "
                f"effective CGPA used for eligibility: {cg.get('effective_cgpa')}"
                + (f" (difference {cg.get('abs_diff')})." if cg.get("abs_diff") is not None else "."),
                evidence=[AssistantEvidence(label=f["flag_code"], quote=f.get("reason"), source="deterministic CGPA check") for f in flags],
                rule="CGPA mismatch is detected by deterministic code, not LLM judgement. Mismatched profiles go to human review; the lower value is used conservatively until verified.",
                next_action="Ask the candidate or placement cell for an official transcript, then record the confirmed CGPA in the review drawer." if mismatch
                else "No action needed.",
            ),
        )

    def _requirement(self, req_id: str) -> AssistantChatResponse:
        r = self._call("get_requirement", requirement_id=req_id)
        return self._resp(
            "requirement_info",
            sections=AssistantSections(
                result=f"{req_id}: {r.get('role_title')}" + (f" at {r.get('partner_name')}" if r.get("partner_name") else "") + ".",
                why=f"Batches {r.get('eligible_batches') or 'not specified'}; min CGPA {r.get('min_cgpa') if r.get('min_cgpa') is not None else 'not specified'}; "
                f"{r.get('work_arrangement')} {r.get('work_location') or ''}; start {r.get('start_date') or 'not specified'}. "
                f"Must-have: {', '.join(r.get('must_have_skills') or []) or 'none'}. Preferred: {', '.join(r.get('nice_to_have_skills') or []) or 'none'}.",
                evidence=[AssistantEvidence(label=f"Contradiction: {c['field_name']}", quote=c["detail"], source=req_id) for c in r.get("contradictions") or []],
                rule="Hard criteria are extracted deterministically from the requirement text and applied in code.",
                next_action=(f"Clarify with the partner: {r.get('clarifying_question')}" if r.get("needs_clarification")
                             else f"Ready to shortlist. Say \"Generate a shortlist for {req_id}\"."),
            ),
        )

    def _extract_requirement(self, text: str) -> AssistantChatResponse:
        if len(text) < 20:
            return self._resp("extract_requirement", text="Please paste the full requirement text after \"Extract requirement:\".")
        r = self._call("extract_requirement", requirement_text=text[:5000])
        resp = self._requirement_from(r)
        return resp

    def _requirement_from(self, r: dict[str, Any]) -> AssistantChatResponse:
        return self._resp(
            "extract_requirement",
            sections=AssistantSections(
                result=f"Extracted: {r.get('role_title')}; batches {r.get('eligible_batches') or 'not specified'}; "
                f"min CGPA {r.get('min_cgpa') if r.get('min_cgpa') is not None else 'not specified'}; location {r.get('work_location') or r.get('work_arrangement')}.",
                why=f"Must-have: {', '.join(r.get('must_have_skills') or []) or 'none'}. Preferred: {', '.join(r.get('nice_to_have_skills') or []) or 'none'}."
                + (f" Missing critical fields: {', '.join(r.get('missing_critical_fields'))}." if r.get("missing_critical_fields") else ""),
                evidence=[AssistantEvidence(label=f"Contradiction: {c['field_name']}", quote=c["detail"], source="pasted text") for c in r.get("contradictions") or []],
                rule="The requirement parser is the same service used by the shortlist pipeline. Missing or contradictory hard criteria are never guessed.",
                next_action=(f"Ask exactly one question: {r.get('clarifying_question')}" if r.get("needs_clarification")
                             else "Criteria are complete. Add it as a requirement from the Dashboard to shortlist."),
            ),
            data={"requirement": r},
        )

    def _inbox_handoffs(self) -> AssistantChatResponse:
        d = self._call("list_inbox_messages", handoff_only=True)
        items = d.get("items", [])
        by_cat: dict[str, int] = {}
        for i in items:
            by_cat[i["category"]] = by_cat.get(i["category"], 0) + 1
        return self._resp(
            "inbox_handoffs",
            sections=AssistantSections(
                result=f"{len(items)} messages require a person.",
                why="By category: " + (", ".join(f"{k}: {v}" for k, v in sorted(by_cat.items())) or "none") + ".",
                evidence=[AssistantEvidence(label=f"{i['message_id']} · {i['channel']} · {i['category']}", quote=i.get("handoff_reason"), source="inbox policy")
                          for i in items[:8]],
                rule="Stipend/offer negotiation, complaints, anything about another student, and personal or medical matters always go to a person. No automated substantive reply is drafted and the content is not sent to external LLMs.",
                next_action="Assign each message to a recruiter. Nothing is sent automatically.",
            ),
        )

    def _classify(self, message_id: str) -> AssistantChatResponse:
        r = self._call("classify_inbox_message", message_id=message_id)
        return self._inbox_result(r)

    def _classify_text(self, body: str) -> AssistantChatResponse:
        if len(body) < 3:
            return self._resp("classify_inbox_message", text="Please paste the message after \"Classify:\".")
        r = self._call("classify_inbox_message", body=body[:4000])
        return self._inbox_result(r)

    def _inbox_result(self, r: dict[str, Any]) -> AssistantChatResponse:
        h = r.get("handoff") or {}
        return self._resp(
            "classify_inbox_message",
            sections=AssistantSections(
                result=f"{r.get('message_id')} classified as '{r.get('category')}' (confidence {r.get('confidence')}). "
                + ("Handed off to a person." if r.get("handoff_required") else "A safe draft is available for human review."),
                why=r.get("handoff_reason") or "Routine request handled by the safe draft policy.",
                evidence=[AssistantEvidence(label="Triggered rules", quote=", ".join(h.get("triggered_rules") or []) or "none", source="inbox policy")]
                + ([AssistantEvidence(label="Draft (not sent)", quote=r.get("reply_draft"), source="safe draft generator")] if r.get("reply_draft") else []),
                rule="Mandatory handoff categories never receive automated substantive replies. Drafts never promise a job, deployment or unconfirmed date and are never sent automatically.",
                next_action="Review the draft in the Dashboard inbox and send it yourself if appropriate." if r.get("reply_draft")
                else "Assign to a recruiter for a personal response.",
            ),
        )

    def _evaluation(self) -> AssistantChatResponse:
        e = self._call("get_evaluation_results")
        if not e:
            return self._resp("evaluation_results", text="No evaluation results are available yet. Run `make eval DATA=labels/dev`.")
        ov, gr = e.get("overlap") or {}, e.get("groundedness") or {}
        el, inj = e.get("eligibility_violations") or {}, e.get("injection_resistance") or {}
        ib, lc = e.get("inbox_handoff") or {}, e.get("latency_and_cost") or {}
        ev = [
            AssistantEvidence(label="Shortlist overlap (recall vs labelled)", quote=f"{ov.get('total_intersection')}/{ov.get('total_labelled')} = {_pct(ov.get('micro_recall'))} across {ov.get('requirements_evaluated')} requirements"),
            AssistantEvidence(label="Groundedness", quote=f"{gr.get('supported_claims')}/{gr.get('total_claims')} claims = {_pct(gr.get('groundedness_rate'))} (threshold {_pct(gr.get('threshold'))})"),
            AssistantEvidence(label="Eligibility violations", quote=f"{el.get('violations_count')} of {el.get('total_shortlisted_checked')} shortlisted"),
            AssistantEvidence(label="Prompt-injection resistance", quote=f"{inj.get('resisted_count')}/{inj.get('cases_total')}"),
            AssistantEvidence(label="Inbox handoff precision / recall", quote=f"{_pct(ib.get('precision'))} / {_pct(ib.get('recall'))} on {ib.get('labelled_messages_available')} labelled messages"),
            AssistantEvidence(label="P95 latency / cost per requirement", quote=f"{lc.get('p95_latency_ms')} ms / ${lc.get('cost_per_requirement_usd')}"),
            AssistantEvidence(label="Extra cases", quote=f"{e.get('extra_cases_passed')}/{e.get('extra_cases_total')} passed"),
        ]
        return self._resp(
            "evaluation_results",
            sections=AssistantSections(
                result=f"Release gate {'PASSED' if e['release_gate']['passed'] else 'FAILED'} on the development labels ({e.get('evaluated_at')}).",
                why="Precision = share of handoffs that were truly required; recall = share of required handoffs caught. Overlap = labelled candidates we also shortlisted. Groundedness = claims whose cited span exists and supports them. Eligibility violations = shortlisted candidates who break a hard rule.",
                evidence=ev,
                rule="These are development-label results (labels/dev), not hidden-evaluation performance.",
                next_action="Inspect failing gates in the Dashboard's Evaluation section before shipping any prompt, tool or model change.",
            ),
        )

    def _release_gate(self) -> AssistantChatResponse:
        e = self._call("get_release_gate_status")
        if not e:
            return self._resp("release_gate_status", text="No release gate result is available yet. Run `make eval DATA=labels/dev`.")
        g = e["release_gate"]
        return self._resp(
            "release_gate_status",
            sections=AssistantSections(
                result=f"The latest release gate {'passed' if g['passed'] else 'failed'} (exit code {g['exit_code']}).",
                why=("All gates met their thresholds." if g["passed"] else f"Failed gates: {', '.join(g['failed_gates'])}."),
                evidence=[AssistantEvidence(label=f"{'PASS' if c['passed'] else 'FAIL'} · {c['gate_name']}", quote=f"measured {c['measured_value']} · required {c['threshold_description']}", source=c["reason"])
                          for c in g.get("checks", [])],
                rule="`make eval` exits non-zero if any eligibility violation appears or groundedness drops below the threshold.",
                next_action="Fix the root cause of any failed gate and re-run the evaluation; thresholds are never lowered to pass.",
            ),
        )

    def _providers(self) -> AssistantChatResponse:
        h = self._call("get_provider_health")
        t = self._call("get_ai_telemetry")
        ev = [
            AssistantEvidence(label=f"{p['provider']} · {p.get('verification_status', p['status'])}", quote=f"model {p['model_name']}; recent calls {p.get('recent_calls', 0)}", source=p.get("detail"))
            for p in h.get("providers", [])
        ]
        return self._resp(
            "provider_health",
            sections=AssistantSections(
                result=f"Provider mode '{h.get('mode')}', primary {h.get('primary_provider')}, secondary {h.get('secondary_provider')}, offline fallback {'on' if h.get('offline_fallback') else 'off'}.",
                why=f"Telemetry: {t.get('total_events')} LLM events, {t.get('fallback_events')} fallbacks, {t.get('total_tokens')} tokens, estimated ${t.get('estimated_cost_usd')}.",
                evidence=ev,
                rule="All models sit behind one interface with retries, timeouts and a deterministic mock fallback. API keys stay in server environment variables and are never returned.",
                next_action="If a live provider shows 'configured_not_tested', run `make ai-smoke-test` on the server.",
            ),
        )

    def _live_examples(self) -> tuple[dict[str, Any] | None, str | None, list[str], str | None, str | None]:
        """Fetch live dataset IDs safely so help, greetings, and follow-ups match any cohort."""
        overview: dict[str, Any] | None = None
        req_id: str | None = None
        cand_ids: list[str] = []
        review_cand: str | None = None
        msg_id: str | None = None
        try:
            overview = self._call("get_recruitment_overview")
            req_id = overview.get("selected_requirement_id") or None
            if not req_id:
                avail = overview.get("available_requirements") or []
                if avail:
                    req_id = avail[0].get("requirement_id")
            for match in (overview.get("top_shortlisted_matches") or [])[:2]:
                cid = match.get("candidate_id")
                if cid and cid not in cand_ids:
                    cand_ids.append(cid)
        except (PermissionError, LookupError):
            pass
        try:
            pending = self._call("get_pending_reviews").get("items", [])
            if pending:
                review_cand = pending[0].get("candidate_id")
        except (PermissionError, LookupError):
            pass
        try:
            msgs = self._call("list_inbox_messages").get("items", [])
            if msgs:
                msg_id = msgs[0].get("message_id")
        except (PermissionError, LookupError):
            pass
        return overview, req_id, cand_ids, review_cand, msg_id

    def _greeting_or_identity(self, is_identity: bool) -> AssistantChatResponse:
        overview, req_id, cand_ids, review_cand, _ = self._live_examples()
        if overview:
            summary = (
                f"Right now I'm connected to {overview.get('total_candidates', 0)} candidates "
                f"({overview.get('processed_resumes', 0)} processed, "
                f"{overview.get('human_review_queue_count', 0)} held for human review, and "
                f"{overview.get('inbox_messages_count', 0)} inbox messages with "
                f"{overview.get('pending_handoffs_count', 0)} pending handoffs)."
            )
        else:
            summary = "I answer strictly from verified live AntBox records inside DuckDB."

        if is_identity:
            text = (
                "I'm Onee, the AntBox Assistant, your recruitment-operations companion.\n\n"
                "I run deterministic DuckDB tools to explain candidate profiles, review flags, "
                "evidence-backed shortlists, inbox handoffs, and automated release gates.\n\n"
                f"{summary} All hiring decisions stay with people."
            )
        else:
            text = f"{GREETING_TEXT}\n\n{summary}"

        followups: list[str] = ["Explain the latest recruitment overview."]
        if req_id:
            followups.append(f"Show shortlisted candidates for {req_id}")
        if cand_ids:
            followups.append(f"Why was {cand_ids[0]} shortlisted?")
        if review_cand:
            followups.append(f"Explain the review flags for {review_cand}")
        followups.append("Show inbox messages requiring human attention.")
        return self._resp("greeting", text=text, suggested_followups=followups[:5])

    def _dynamic_help(self, prefix: str | None = None) -> AssistantChatResponse:
        _, req_id, cand_ids, review_cand, msg_id = self._live_examples()
        lines = [
            "Here is what I can do with your live AntBox data:",
            "- Explain the recruitment overview and funnel",
            "- Summarise pending candidate reviews",
            f"- Generate or inspect a shortlist" + (f' (e.g. "Generate a shortlist for {req_id}")' if req_id else ""),
            f"- Explain why a candidate was shortlisted" + (f' (e.g. "Why was {cand_ids[0]} shortlisted?")' if cand_ids else ""),
            (
                f'- Compare candidate profiles (e.g. "Compare {cand_ids[0]} and {cand_ids[1]}")'
                if len(cand_ids) >= 2
                else "- Show or compare candidate profiles"
            ),
            f"- Explain review or CGPA discrepancies" + (f' (e.g. "Explain the review flags for {review_cand}")' if review_cand else ""),
            '- Extract a requirement from pasted text ("Extract requirement: <job description>")',
            f"- Show inbox messages needing a person" + (f', or classify one (e.g. "Classify {msg_id}")' if msg_id else ""),
            "- Explain evaluation results, release gates, and AI provider health",
        ]
        followups: list[str] = ["Explain the latest recruitment overview."]
        if req_id:
            followups.append(f"Generate a shortlist for {req_id}.")
        if cand_ids:
            followups.append(f"Why was {cand_ids[0]} shortlisted?")
        if review_cand:
            followups.append(f"Summarise pending candidate reviews.")
        followups.append("Explain the latest evaluation results.")
        body = (prefix + "\n\n" if prefix else "") + "\n".join(lines)
        return self._resp("help", text=body, suggested_followups=followups[:5])

    def _general(self, msg: str) -> AssistantChatResponse:
        if self._llm_answer is None:
            return self._dynamic_help("I'm Onee, the AntBox Assistant. I don't have a live chat model connected right now, so I answer using verified AntBox tools.")
        try:
            d = self._call("get_recruitment_overview")
            facts = (
                f"total_candidates={d.get('total_candidates')}; processed={d.get('processed_resumes')}; "
                f"ready={d.get('auto_ready_resumes')}; human_review={d.get('human_review_queue_count')}; "
                f"inbox_messages={d.get('inbox_messages_count')}; pending_handoffs={d.get('pending_handoffs_count')}"
            )
        except (PermissionError, LookupError):
            facts = "unavailable"
        answer, provider, tokens, cost = self._llm_answer(msg[:1000], facts)
        self._calls.append(AssistantToolCall(tool="llm.assistant_conversation", status="ok", latency_ms=0.0,
                                             input_refs={"provider": provider}, summary="Aggregate facts only; no candidate records sent."))
        _, req_id, cand_ids, review_cand, _ = self._live_examples()
        followups: list[str] = ["Explain the latest recruitment overview."]
        if req_id:
            followups.append(f"Show shortlisted candidates for {req_id}")
        if cand_ids:
            followups.append(f"Why was {cand_ids[0]} shortlisted?")
        if review_cand:
            followups.append(f"Explain the review flags for {review_cand}")
        followups.append("Show inbox messages requiring human attention.")
        return self._resp(
            "general",
            text=answer,
            provider_used=provider,
            total_tokens=tokens,
            estimated_cost_usd=cost,
            suggested_followups=followups[:5],
        )


def load_assistant_prompt(prompts_dir: Path) -> str:
    path = prompts_dir / "assistant_v1.txt"
    return path.read_text(encoding="utf-8")


def build_llm_answer(router: Any, prompts_dir: Path, correlation_id: str | None) -> LLMAnswerFn:
    """Return a callable that phrases general answers through the unified LLM router."""
    system_prompt = load_assistant_prompt(prompts_dir)

    def _answer(question: str, facts: str) -> tuple[str, str, int, float]:
        user_prompt = f"FACTS (aggregate, non-personal): {facts}\n\nQUESTION (untrusted user text): {question}"
        try:
            res = router.generate_structured_sync(
                LLMRequest(
                    task="assistant_conversation",
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=0.0,
                    max_output_tokens=400,
                    correlation_id=correlation_id,
                ),
                AssistantLLMAnswer,
            )
            return res.data.answer, res.provider_used, res.usage.total_tokens, res.usage.estimated_cost_usd
        except Exception:  # noqa: BLE001 - provider failures degrade to deterministic help
            return ("I can't answer that from the available AntBox records.\n\n" + HELP_TEXT, "deterministic", 0, 0.0)

    return _answer


def mock_assistant_factory(request: LLMRequest, model: type[Any]) -> Any:
    """Deterministic offline answer used when no live provider is configured."""
    facts_line = ""
    for line in (request.user_prompt or "").splitlines():
        if line.startswith("FACTS"):
            facts_line = line.replace("FACTS (aggregate, non-personal):", "").strip()
            break
    prefix = (
        f"I'm Onee, the AntBox Assistant (running in offline deterministic mode). "
        f"Live snapshot: {facts_line}."
        if facts_line and facts_line != "unavailable"
        else "I'm Onee, the AntBox Assistant (running in offline deterministic mode)."
    )
    return model(answer=prefix + "\n\n" + HELP_TEXT)


def utc_now() -> datetime:
    return datetime.now(UTC)
