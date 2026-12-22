# Screen Recording Script (Short Natural Version)

Simple everyday English, matching the exact order of your walkthrough. Timestamps are approximate pacing.

---

### 1. Navbar (`0:00 - 0:30`)
*Show: Top banner, logo, Dashboard / AI Assistant toggle, Take Tour button, theme switch.*

Hi, I am Mohammad Fayas Khan, and this is AntBox HireLens for the AntBox Career Sprint AI Engineer assignment. The brief said getting an agent to work once is just a demo, and proving it works on messy data is the real job. So I kept everything in 2 simple pages: Dashboard and AI Assistant. There is no login wall, so reviewers can open and explore it right away, along with a theme toggle and a guided tour button.

---

### 2. Guided Tour (`0:30 - 1:30`)
*Show: Click `Take Tour` and step through both pages.*

I added a 12-step guided tour so anyone, even without a tech background, can understand the app. It highlights each card with a plain explanation and why it matters. After finishing the Dashboard, it automatically switches to the AI Assistant page and walks through the controls, Onee, and prompt chips.

---

### 3. Overview and Pipeline (`1:30 - 2:30`)
*Show: Top KPI tiles, `REQ-01` funnel, pipeline chart, Cohort Status dial, score curve.*

On the Dashboard, all numbers come from my local database: 300 students, 300 resumes read, 239 ready to screen, and 61 held for human review. The funnel tracks 1 role at a time so runs never mix: 300 applied, 300 processed, 99 eligible, and 10 shortlisted. My main choice was keeping hard rules out of the AI. Eligibility checks batch, CGPA, location, and start date first in plain code and SQL for $0. The circle chart splits all 300 students into 4 non-overlapping groups, and the curve shows exact scores for the top 10.

---

### 4. Requirement and Shortlist Cards (`2:30 - 3:30`)
*Show: `REQ-01` side-by-side cards, open `#1 S0086`, glance at `Excluded` and `Execution Trace`, switch to `REQ-04` and click `Generate Shortlist`.*

Here, rules are on the left and the top 10 list is on the right, scrolling separately side by side. Opening the top student shows the score breakdown: 65% must-have skills, 25% preferred skills, and 10% sprint score. Every reason points to an exact line from the resume. No span means no claim. The excluded tab shows who stayed out, and the trace logs latency, tokens, and cost. If a requirement contradicts itself, like `REQ-04`, the agent stops and asks 1 clear question instead of guessing. Domain calls like Bhubaneswar and Cuttack sharing a metro area are noted in my assumptions file.

---

### 5. Candidate Verification and Inbox (`3:30 - 4:30`)
*Show: Candidate Verification drawer, then Inbox Operations filters.*

Candidate Verification uses code checks to catch blank resumes, CGPA mismatches, shared or wrong emails, and another student's name inside a resume. Form data and resume data stay separate, and reviewer decisions are saved as new entries without overwriting originals. Below that, out of 120 inbox messages, 69 are blocked before any AI sees them because they cover stipends, offers, complaints, health or personal notes, or another student. The other 51 get safe copy-only drafts that never promise a job or date, and nothing auto-sends.

---

### 6. Evals and System Settings (`4:30 - 5:30`)
*Show: Evaluation & Release Health, expand a gate and `60/60` cases, glance at System & Administration.*

1 command runs the full eval against the dev labels with a fixed seed, clearly marked as dev results. We get 0 eligibility violations, 100% groundedness across 232 claims, 7 out of 7 prompt-injection blocks, 100% inbox handoff precision and recall, and 60 out of 60 extra test cases passing, double the 30 required. In offline mode, it takes about 115 milliseconds and costs $0 per role. Raw overlap is 82% because 7 students were held for review, and 100% among allowed students.

From my traces, I fixed 3 real bugs in my eval report: whole-word matching so SQL stops colliding with PostgreSQL, removing dates before scanning batch years, and catching polite indirect complaints, which raised inbox recall from 91% to 100%. Below, Gemini, Groq, and Mock share 1 swappable interface with no keys exposed.

---

### 7. AI Assistant and Onee (`5:30 - 6:45`)
*Show: AI Assistant page, overview prompt, shortlist confirmation gate, Onee voice demo.*

On the AI Assistant page, Onee uses the same verified database tools with saved chat history, streaming replies, and Groq voice using Whisper to listen and Orpheus to speak back on separate voice keys. Focus glides up to the chat while answering and back down to Onee when done. Factual replies show Result, Why, Evidence, Rule, and Next Action. State-changing actions like shortlisting always ask to confirm first, and prompt chips update automatically for whichever dataset is loaded.

---

### 8. GitHub Repo and AI Usage (`6:45 - 7:30`)
*Show: `https://github.com/MohammadFayasKhan/AntBoxHirelens` README, diagrams, screenshots, `AI_USAGE.md`.*

Here is the GitHub repo with clean commits, diagrams, screenshots, versioned prompts, tests, evals, and docs. I used Antigravity to help scaffold files, schemas, UI, and tests, never pasting raw resumes, names, emails, or messages into prompts. I logged mistakes I caught in my AI usage file, like a link check flagging 295 normal GitHub links, an injection check flagging 109 normal AI resumes, a Gemini schema mismatch, and an unavailable Groq model name. Secrets, raw data, and the brief PDF stay out of git.

---

### 9. Render Status, Logs, and Live Link (`7:30 - 8:15`)
*Show: Render status and logs, then open `https://antboxhirelens.onrender.com`.*

Finally, here is the Render deployment showing the live Docker build, healthy startup logs, and passing health checks. It runs on safe synthetic demo records so no confidential data is online, with offline fallback if no keys are set. Opening the live link shows the same 2-page app, tour, and dataset-aware Onee running cleanly. Thanks for watching, and I am happy to walk through any part of the code on the review call.
