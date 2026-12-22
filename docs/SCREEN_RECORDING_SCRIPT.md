# Screen Recording Script (3–4 Minute Walkthrough)

1. **0:00–0:30: Dashboard & Privacy Baseline**
   - Open `/` (`Operations Dashboard`). Show live DuckDB metrics (`300` candidates, `300` resumes, `61` review queue, `120` inbox, `69` mandatory handoffs), `Release Gate: PASS`, and `AI Provider Health` (no keys displayed).
2. **0:30–1:15: Shortlist Studio & Clarification Gate**
   - Select `REQ-01` → run or open trace showing 65/25/10 score breakdown and verbatim `[resumes/S*.txt start:end]` citations.
   - Select `REQ-04` (CGPA conflict) or `REQ-06` (remote vs on-site conflict) → show `clarification_required` stopping with **exactly one** clarifying question.
3. **1:15–1:55: Candidate Intelligence & Human Review Queue**
   - Open a flagged candidate in `/candidates/:id` showing the 3-way separation: registration data, resume-extracted spans, and manual review decisions.
   - Open `/review-queue` → filter by flag code → record an append-only reviewer explanation. Emphasize original resume/CGPA is never overwritten.
4. **1:55–2:30: Inbox Operations**
   - Filter to `Mandatory handoff only` → show `complaint`, `stipend_question`, `offer_question`, `personal_medical`, and `about_another_student` with `reply_draft=null` and zero LLM calls.
   - Filter to `Safe drafts only` → edit and validate a draft; point out drafts are copy-only and never auto-sent.
5. **2:30–3:10: Evaluation Center & AI Control Center**
   - Open `/evaluations` → show `100%` groundedness, `0` eligibility violations, `60/60` adversarial/synthetic cases, `100%` inbox handoff P/R/F1 on `labels/dev` (clearly noted as development labels).
   - Open `/ai-control` → show Gemini (`gemini-2.5-flash`), Groq (`openai/gpt-oss-120b`), and Mock status + routing controls (no secrets in browser).
6. **3:10–3:45: Terminal Proof**
   - Run `make ai-smoke-test` (5/5 synthetic live Gemini/Groq/failover/mock checks) and `make secret-scan` (`0` secrets).
