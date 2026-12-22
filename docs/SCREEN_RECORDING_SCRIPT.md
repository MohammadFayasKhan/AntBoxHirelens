# Screen Recording Script (Natural Spoken Words + Simple Numbers)

Keep `http://127.0.0.1:8000` open in your browser and a terminal open in `/Users/fayaskhan/Desktop/AntBox`. Never open `.env` on camera.

---

### 1. Intro and Overview (`0:00 - 0:40`)
*Show: `http://127.0.0.1:8000/` top cards and the single-role funnel for `REQ-01`.*

Hi, I am Mohammad Fayas Khan, and this is AntBox HireLens, my submission for the AntBox Career Sprint AI Engineer assignment. The brief said that getting an agent to work once is just a demo, and proving that it works across messy data and handles failures well is the real job. So that is how I built it. On the main dashboard, all the numbers come straight from my local database. There are 300 students, 300 resumes read, 239 profiles ready for screening, and 61 profiles held back for a person to check. Right below that is the funnel for one role at a time, moving from 300 applications, to 300 processed, to 99 eligible, to 10 shortlisted. I kept it to one role per view so numbers from different roles never get mixed together.

---

### 2. How the System Separates Code and AI (`0:40 - 1:10`)
*Show: Interactive pipeline, click `Eligibility SQL`, hover the Cohort Status dial and score curve.*

The main decision I made was keeping hard rules away from the language model. As this flow shows, the system reads every resume into a structured profile first, and then checks batch, CGPA cutoff, location, and availability in plain code and SQL before any AI call happens. That means it costs nothing and cannot bend or hallucinate a rule. Below that, the circle chart splits all 300 students into 4 separate groups so it always adds up to 300. Next to it, the curve lets you hover over the top 10 shortlisted students and see each ranking score.

---

### 3. The Shortlist Agent (`1:10 - 1:55`)
*Show: `REQ-01` side-by-side cards, open `#1 S0086`, glance at `Excluded` and `Execution Trace`, then switch to `REQ-04` and click `Generate Shortlist`.*

Here, the partner requirement sits on the left and the ranked shortlist sits on the right, and both cards scroll on their own so you can compare rules and proof side by side. When I open the first student, you can see the score breakdown: 65% for must-have skills, 25% for nice-to-have skills, and 10% for the career sprint score. Every single reason points to an exact line from the resume or sprint notes. If there is no matching line, the system does not make the claim. The excluded tab shows why other students stayed out, and the execution trace records every tool used, how long it took, tokens, and cost. When a requirement contradicts itself or misses something important, the agent does not guess. It stops and asks 1 clear clarifying question. Any assumptions I made, like treating Bhubaneswar and Cuttack as one metro area, are written down clearly in my assumptions file.

---

### 4. Messy Resumes and the Inbox Agent (`1:55 - 2:40`)
*Show: Candidate Verification, open one flagged student drawer and close it. Then Inbox Operations: `Mandatory handoff only` and `Safe drafts only`.*

In Candidate Verification, fixed checks in code catch empty or broken resumes, CGPA differences between the form and the resume, shared or mismatched emails, and resumes that still contain another student's name. When I open a student, the registration details and the resume details stay separate. When a reviewer records a decision, it is saved as a new entry without overwriting the original resume or form. Below that is Inbox Operations for the 120 messages from students and placement cells. 69 messages are stopped before any AI sees them because they are about stipends, offers, complaints, personal or medical issues, or another student. The remaining 51 routine messages get safe drafts that never promise a job, a deployment, or an unconfirmed date, and nothing is ever sent automatically.

---

### 5. Evaluation Report and Bugs I Fixed (`2:40 - 3:25`)
*Show: Evaluation & Release Health, open one release gate card and the `60/60` extra test cases.*

For evaluations, 1 single command runs the full check against the development labels using a fixed seed, and I clearly mark these as development results rather than hidden evaluation results. Right now there are 0 eligibility violations across 60 shortlisted entries, 100% of all 232 reasons point to verified source lines, all 7 prompt-injection test resumes are blocked, inbox handoff precision and recall are both 100%, and all 60 extra test cases pass, which is double the 30 requested in the brief. Without live AI calls, it finishes in around 115 milliseconds and costs $0 per requirement. The overlap with the development shortlist is about 82% because 7 students were intentionally held back for human review. Among the students allowed through that check, it matched all 100%.

Reading my own traces helped me catch 3 real bugs that I wrote up in my evaluation report. First, short skill names like SQL matched inside longer words like PostgreSQL, which rejected 66 valid skills until I matched whole words only. Second, a joining date on the same line as a batch requirement leaked its year into the batch filter, so I removed dates before reading batch years. Third, polite indirect complaints slipped past my first simple word check, and fixing that raised inbox handoff recall from 91% to 100%.

---

### 6. What I Built Beyond the Assignment (`3:25 - 4:00`)
*Show: Click `AI Assistant`, click `Explain the latest recruitment overview.`, ask `Generate a shortlist for REQ-01.`, point to `Talk to Onee` and `Take Tour`, briefly show `https://antboxhirelens.onrender.com`.*

Beyond what the brief asked for, I built a clean 2-page web app styled like AntBox with no login wall on the demo link, plus a 12-step guided tour that walks through both pages in plain English. On the AI Assistant page, I built Onee, a chat and voice helper that connects to the exact same local database tools using Groq voice to listen and speak back naturally. Every answer shows the result, why it happened, the evidence, the rule, and the next step, and actions like running a shortlist always ask you to confirm first. The suggested questions and replies also adjust automatically to whichever dataset is loaded, including the safe demo version deployed live on Render.

---

### 7. AI Tools and Final Verification (`4:00 - 4:35`)
*Show: Briefly open `AI_USAGE.md`, then run `pytest -q`, `make eval DATA=labels/dev`, and `python scripts/secret_scan.py` in the terminal.*

I used the Antigravity coding assistant to help set up the project structure, data models, user interface, and tests, while keeping raw resumes, names, emails, and message bodies out of my prompts. I checked every output and caught real mistakes, including a link checker that marked 295 normal GitHub links as broken, an injection check that flagged 109 normal AI resumes, a schema mismatch with Gemini, and a Groq model name that was not available. Everything is written down honestly in my AI usage log. Here in the terminal, all 113 automated Python tests and 4 frontend tests pass, the evaluation command exits cleanly with 0 failed gates, and the secret scan finds 0 leaked keys. All API keys stay in the local environment file, and the raw data pack and sprint brief stay out of version control. Thank you for watching, and I am happy to walk through any part of the code during the review call.
