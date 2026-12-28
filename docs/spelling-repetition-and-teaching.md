# Spelling Word Repetition & Teaching — Requirements and Design

**Status:** Draft for Review  
**Scope:** Grade 1 AI Tutor (extensible to all grade levels via `curriculum/grade-<N>/`)  
**Integrates with:** `curriculum_loader.py`, `database.py`, `event_bus.py`, `qr_session_bridge.py`, `handwriting_evaluator.py`, `server.py`, and `themes/*.theme.json`

---

## 1. Goals & Core Requirements

Add a **Spelling Word Teaching & Spaced Repetition** system to the AI Tutor with seven core capabilities:

1. **Teaching Component**: Explicitly introduce new spelling words (and re-teach struggling words) using audio read-aloud, phonics/syllable breakdown, example sentences, and guided practice before testing recall.
2. **Mnemonics & Memory Tricks**: Attach memorable hooks to irregular / rule-exception ("heart") words (e.g., `their` has an **`i`** like a person because it belongs to people, contrasting with `there`; `said` / `says`), and automatically surface or co-create mnemonics whenever a word is repeatedly missed.
3. **Warmup Repetition Integration**: Mix repeating spelling words directly into the **daily warmup** (alongside the existing home-row typing warmup).
4. **Balanced 3-Bucket Warmup Mix**: Each warmup spelling set intentionally combines:
   - **Confident / Mastered words** (repeatedly spelled correctly) — reinforces long-term retention and builds momentum.
   - **Developing words** (only a few correct attempts so far) — strengthens emerging recall.
   - **Challenging words** (recent misses, low recent accuracy, or stepped back) — gives targeted practice without overwhelming the child.
5. **Rich Per-Word Tracker & Timeline**: Track lifetime `correct_count`, lifetime `incorrect_count`, and a **timestamped attempt timeline** that answers recency questions (e.g., *"Were the correct attempts recent or weeks ago?"*, *"Did they get it right across multiple days or just once?"*).
6. **6-Level Progression System (Level 0 + 5 Active Mastery Tiers) & Multi-Layered Celebrations**:
   - **Level 0:** `Not Started` (words in the bank/school list not yet introduced)
   - **Levels 1–5:** 5 active mastery tiers *(aligned to your existing 5-tier summary—labels & tier criteria will be plugged directly into this table once provided)*
   - **High-Motivation Micro-Celebrations**: Celebrates both **level-ups** and **non-level-up progress** (getting closer than last time, fixing a tricky letter, effort/grit tokens, and visible progress-to-next-level meters).
7. **Dual Answer Modes & School Word Import**: Support both **keyboard typing** and **handwritten paper photo** (via existing QR Phone Capture + Gemini Vision), plus importing weekly school spelling lists (e.g., from Alison Thomas's emails).

---

## 2. Progression Step System (Level 0 + 5 Active Mastery Tiers)

There are **6 total levels (`0` through `5`)**:
- **Level 0 (`Not Started`)**: Words loaded from the curriculum or school spelling list that haven't been introduced yet.
- **Levels 1–5 (5 Active Tiers)**: The active mastery ladder. *(Pending your existing 5-tier summary: the tier names and exact thresholds below are configurable defaults ready to be mapped 1-to-1 to your existing 5-tier definitions.)*

Unlike a basic flashcard/Leitner box that only counts consecutive hits, promotion uses **streaks + recency + multi-day spacing**, and demotion is **gentle** so a single slip never erases a child's hard work.

### 2.1 Level Definitions & Promotion / Step-Back Rules

| Level | Default Label *(Replace with your 5-tier names)* | Target Review Interval | Promotion Requirement (Move Up) | Gentle Step-Back Rule (On Miss) |
| :--- | :--- | :--- | :--- | :--- |
| **0** | **Not Started** | Waiting in queue | Complete guided teaching + **1** unassisted correct recall → Level 1 | Stays at Level 0; gentle hint / retry |
| **1** | **Tier 1 (Starting / Learning)** | 1 day | **2** correct in last 3 attempts **AND** current streak ≥ 2 → Level 2 | Stays at Level 1; 2 consecutive misses → flag `needs_reteach` + offer Mnemonic |
| **2** | **Tier 2 (Building)** | 2–3 days | **3** correct in last 4 attempts **AND** current streak ≥ 2 **AND** correct on ≥ 2 distinct days → Level 3 | 1 miss: stays at Level 2 (shortens review to 1 day); 2 misses in last 3 → Level 1 + Mnemonic |
| **3** | **Tier 3 (Getting Strong)** | 5–7 days | **3** correct in last 4 attempts **AND** current streak ≥ 2 **AND** correct on ≥ 2 distinct days at Tier 3 → Level 4 | 1 miss: stays at Level 3 (`review_soon`); 2 misses in last 3 → Level 2 |
| **4** | **Tier 4 (Almost Mastered)** | 10–14 days | **4** correct in last 5 attempts **AND** current streak ≥ 3 **AND** correct on ≥ 3 distinct days (≥ 1 within last 14 days) → Level 5 | 1 miss: gentle step-back to Level 3 (not Level 1) |
| **5** | **Tier 5 (Mastered)** | 21–30 days (maintenance) | Remains Mastered; earns periodic "Gold Star Refresh" badges on maintenance hits | 1 miss: stays Level 5 with `review_soon` (2 days); 2nd consecutive miss → Level 4 |

```mermaid
stateDiagram-v2
    [*] --> Level0_NotStarted: Word added from curriculum / school email
    Level0_NotStarted --> Level1: Guided teach + 1 correct
    Level1 --> Level2: Streak >= 2 & 2/3 recent
    Level2 --> Level3: Streak >= 2, 3/4 recent, >= 2 days
    Level3 --> Level4: Streak >= 2, 3/4 recent, spaced days
    Level4 --> Level5_Mastered: Streak >= 3, 4/5 recent, >= 3 days
    Level4 --> Level3: Miss (gentle step-back)
    Level3 --> Level2: 2 misses in last 3
    Level2 --> Level1: 2 misses in last 3
    Level5_Mastered --> Level4: 2 consecutive misses
```

### 2.2 Timeline & Recency Analytics

Every attempt is stored in an append-only timeline, allowing the tracker to compute:

- **Lifetime totals**: `correct_count`, `incorrect_count`, `total_attempts`, lifetime accuracy.
- **Recent window accuracy**: Accuracy over the **last 5 attempts** (e.g., `4/5` = 80%) and over the **last 14 days**.
- **Recency-weighted mastery score** (`0.0` to `1.0`): Exponentially weights recent attempts higher than old attempts using decay factor $\lambda$ over attempt order (and time elapsed), so a word that was missed 5 times a month ago but spelled right 4 times this week is recognized as **improving / strong**, while a word spelled right 5 times a month ago and missed twice this week is flagged as **slipping / challenging**.
- **Recency trend indicator**:
  - `rising` — recent accuracy > older accuracy (e.g., all recent attempts are correct)
  - `steady` — consistently strong or consistently new
  - `slipping` — previously correct, but recent miss(es) or stale beyond 2× target interval
- **Distinct-day spacing count**: Number of unique local calendar days with a correct recall (prevents same-minute cramming from jumping straight to `Mastered`).

---

## 3. Warmup Selection Algorithm (3-Bucket Mix)

Daily warmup runs at the start of a session and pairs with the existing typing warmup (`role: "daily_warmup"`).

### 3.1 Default Warmup Set Composition

Configurable in `lesson-plan.json` under `session_defaults.spelling_warmup` (default **6 words** per warmup):

| Bucket | Default Quota | Eligibility Criteria | Priority Order Inside Bucket |
| :--- | :---: | :--- | :--- |
| **Challenging** | **2 words** | `needs_reteach = true`, OR recent accuracy < 60%, OR `incorrect_count >= correct_count` (with ≥ 1 miss), OR stepped back recently | Most overdue / lowest recency score first |
| **Developing** | **2 words** | Levels **1–3**, has ≥ 1 correct attempt, not in Challenging bucket | Due for review (`next_review_at <= now`) first, then fewest recent attempts |
| **Confident** | **2 words** | Levels **4–5** with strong recent accuracy | Longest time since last review first (spaced maintenance) |

### 3.2 Cold-Start & Fallback Rules

On Day 1 (or early weeks) when a child doesn't yet have words in every bucket:
1. If **Confident** has fewer than 2 words, backfill from **Developing** (highest streak first).
2. If **Challenging** has fewer than 2 words, backfill from **Developing** (lowest streak first) or pull **1 New** word into a quick teach-then-practice slot.
3. Never repeat the exact same word twice in the same warmup set (except an immediate retry after a miss during that warmup).
4. **Ordering within the warmup (Confidence Sandwich)**: Start with **1 Confident** word (quick win), interleave **Challenging** and **Developing** words in the middle, and finish with a **Confident** or near-promotion word so the warmup ends on a high note.

---

## 4. Spelling Teaching Component & Mnemonics System

### 4.1 Teach → Guided Practice → Recall Flow

Words enter the active pool (moving from **Level 0 → Level 1**) through a structured, Grade-1-friendly flow (also triggered automatically as a short **Re-Teach** when a word hits `needs_reteach = true`):

1. **Hear & See (Introduce)**:
   - Plays `read_aloud_text` (word + kid-friendly example sentence, e.g., *"ship — The big ship sailed on the sea."*).
   - Displays the word with **phonics / chunk highlights** (e.g., `sh` + `i` + `p`) and a short tip (e.g., *"s and h together say /sh/"*).
   - If the word is flagged as a **rule exception** (`is_rule_exception = true`) or has a **mnemonic** attached, displays the **Memory Trick Card** right away!
2. **Guided Practice (Copy / Trace)**:
   - **Typing mode**: Child types the word while the chunked model (and any highlighted mnemonic letter) is still visible.
   - **Paper photo mode**: Child writes the word on paper using `paper_layout_hint` and captures via QR phone bridge.
3. **Unassisted Recall (Check)**:
   - Model is hidden; child hears the word again and spells it from memory (typing or paper photo).
   - Correct recall promotes the word from `Level 0 (Not Started)` → `Level 1` and triggers the first **Level-Up Celebration**!
   - Incorrect recall shows a gentle letter-by-letter comparison (green for matching letters, warm amber for letters to fix—never harsh red), surfaces the word's mnemonic hint if available, and lets the child try once more.

### 4.2 Mnemonics & Memory Tricks (Rule Exceptions & Sticky Words)

Many English spelling words break regular phonics rules (e.g., `said`, `says`, `their`, `because`, `friend`) or get confused with homophones (`their` vs. `there`). The tutor supports a first-class **Mnemonics** system:

- **Structured Mnemonic Fields** (stored in curriculum JSON and/or customizable in SQLite):
  - `is_rule_exception`: boolean (marks "heart words" / sight-word exceptions).
  - `mnemonic_text`: kid-friendly story or hook — e.g. for **`their`**: *"Belongs to people! The **i** looks like a little person standing inside th-e-**i**-r."*
  - `mnemonic_highlight_chars`: letter indices/characters to visually spotlight (e.g., highlight the **`i`** in `their` with a small person icon, or **`ai`** in `said`).
  - `contrast_word` & `contrast_note`: optional pair to distinguish look-alikes (e.g., `there` = *"has **here** inside it — it's a place!"* vs. `their` = *"has a person **i** — it belongs to people!"*).
  - `custom_mnemonic_text`: parent- or child-created memory trick that overrides or supplements the default (kids remember tricks they helped invent!).
- **Two Automatic Exploration Triggers**:
  1. **Known Rule Exceptions (`is_rule_exception = true`)**: Proactively shown during initial Teaching (Level 0 → 1) so the child learns the memory trick before bad habits form.
  2. **Repeatedly Missed Words** (e.g., ≥ 2 misses in recent attempts, or `needs_reteach = true`): Automatically opens the **"Memory Trick Workshop"** during re-teach—showing the built-in mnemonic (or offering an AI-generated suggestion if none exists yet) and letting the parent/child save a custom trick for that word.

---

## 5. Celebration & Keeping Motivation High (Even Without Leveling Up!)

A key design goal for Grade 1 learners is that **effort and incremental progress are ALWAYS visible and celebrated**, even on days when a tough word doesn't jump to the next level yet.

### 5.1 Level-Up Celebrations (`level_after > level_before`)

- **Immediate Celebration Banner / Overlay**: Announces the promotion (e.g., *"Level Up! **ship** climbed from Level 1 → Level 2!"*), plays a subtle chime (from `theme.assets.sound_effects`), and shows an animated badge/star burst (respecting `themes/*.theme.json` tokens so the default `blank` theme stays calm and uncluttered).
- **Special Mastered Celebration (Level 5)**: Awards a permanent star/crown on the **Word Ladder** and bonus points aligned with `scoring_defaults`.
- **Word Ladder Board**: Visual ladder for Levels 1–5 (plus a collapsible Level 0 "Up Next" tray) showing every word with a compact **timeline dot strip** (e.g., `○ ● ● ● ●`) so both child and parent can immediately see recent momentum.

### 5.2 Micro-Celebrations & Effort Tokens (When a Word Stays on the Same Level)

To keep motivation high when a word isn't ready to move up yet—either because it needs more spaced days, or because the child missed it—the tutor uses **four non-level-up motivators**:

1. **"Closer Than Last Time!" (Progress-Delta Celebration)**:
   - Every attempt computes a **letter-match similarity score** (`0.0`–`1.0`, based on positional + edit-distance letter overlap) and compares it against the child's **previous attempt** on that same word.
   - Even if the word isn't 100% right yet, improving on the previous miss triggers an upbeat micro-celebration:
     - *Example:* Last time `thare` (2/5 letters right) → This time `thier` (4/5 letters right, remembered the `i`!) → **"Getting Closer! You got 4 out of 5 letters — better than last time, and you remembered the person 'i'!"**
2. **Dual-Currency Reward: Mastery Stars + Effort ("Brain-Builder") Tokens**:
   - **Mastery Stars** reward leveling up (`Level 1 → 5`).
   - **Effort Tokens** (e.g., Lightning Sparks / Brain-Builder Coins) reward **grit and persistence**—never tied to perfection:
     - **+1 Effort Token** for tackling a *Challenging* word.
     - **+1 Bounce-Back Token** when the child misses a word, reads the hint/mnemonic, and spells it right on the immediate retry.
     - **+1 Memory-Trick Token** for exploring or creating a mnemonic on a tricky word.
     - **+2 Warmup Finisher Tokens** for completing the daily warmup set.
   - Effort Tokens accumulate on the child's scoreboard alongside points so hard days still feel genuinely rewarding!
3. **Visible "Progress to Next Level" Meter**:
   - When a child spells a word **correctly** but it doesn't cross a level boundary yet (e.g., needs 1 more streak or needs to be recalled on another day), display an animated step-progress bar right on the feedback card:
     - *Example:* **`[● ● ○]` "Awesome! 2 of 3 hits toward Level 3!"** or **`[● ● ●]` "Nailed it! Spell it right on 1 more day to jump to Level 3!"**
   - This makes sure a correct answer *always* visually moves the needle forward.
4. **Comeback / Breakthrough Cheer**:
   - The first unassisted correct recall of a word that previously had ≥ 2 misses triggers a special **"Breakthrough!"** badge & chime, celebrating conquering a tough word even before it qualifies for the next tier.

---

## 6. Dual Input Mode Details (`typing` & `paper_photo`)

| Aspect | Typing Mode (`spelling_typing`) | Paper Photo Mode (`spelling_paper_photo`) |
| :--- | :--- | :--- |
| **Best for** | Fast daily warmups, keyboard reinforcement | Handwriting + spelling together, reversal checks |
| **Prompt delivery** | Audio read-aloud (`Web Speech API`) + replay button + example sentence | Same audio read-aloud + QR code for phone capture |
| **Evaluation** | Deterministic local matcher: trims whitespace, case-insensitive compare, computes letter-level diff & common phonetic/transposition hints | Reuses `QRSessionBridge` + `HandwritingEvaluator` (`Gemini Vision`): transcribes handwritten word, checks exact spelling **and** `watch_reversals` (e.g., `b/d`, `p/q`), links matching `remediation_id` from `handwriting-drills.json` |
| **Switching** | Child or parent can toggle Typing / Paper Photo per warmup or per word | Same toggle; seamlessly uses existing mobile upload page |

---

## 7. Architecture & Codebase Integration

### 7.1 Curriculum Data & Schema

Add a grade-namespaced spelling word bank following the existing curriculum pattern:

- **New schema**: `curriculum/schemas/spelling-bank.schema.json`
- **New Grade 1 word bank**: `curriculum/grade-1/exercises/spelling-words.json`
- **Update `curriculum/grade-1/lesson-plan.json`**:
  - Add `"spelling_sources": ["exercises/spelling-words.json"]`
  - Add `session_defaults.spelling_warmup` config (`total_words: 6`, `mix: { challenging: 2, developing: 2, confident: 2 }`, `default_input_mode: "typing"`)
  - Add a Grade 1 spelling skill (`ela.spelling.grade1_core`, `role: "daily_warmup"`)

Example word entry in `spelling-words.json` (including mnemonic & school-import metadata):

```json
{
  "word_id": "g1-sp-their",
  "word": "their",
  "skill_id": "ela.spelling.grade1_core",
  "source": "school_email:Alison Thomas",
  "source_week": "2026-W48",
  "phonics_group": "heart_word_homophone",
  "phonics_chunks": ["th", "ei", "r"],
  "is_rule_exception": true,
  "teaching_tip": "Use 'their' when something belongs to people.",
  "mnemonic": {
    "trick_text": "Belongs to people! The 'i' looks like a little person standing inside th-e-i-r.",
    "highlight_chars": ["i"],
    "contrast_word": "there",
    "contrast_note": "'there' has 'here' inside it because it points to a place!"
  },
  "example_sentence": "The kids put on their coats.",
  "read_aloud_text": "Spell the word their. The kids put on their coats. Their.",
  "difficulty": "standard",
  "watch_reversals": ["b", "d"],
  "remediation_id": null
}
```

> **School Email & Parent Custom Words**: Weekly school spelling words (e.g., imported from Alison Thomas's emails) and parent-added words are stored with `source` metadata (`school_email`, `parent_custom`, or `curriculum`) and custom mnemonics in SQLite (`spelling_words_custom`), participating identically in teaching, warmups, and Level 0–5 progression.

### 7.2 SQLite Schema Additions (`src/core/database.py`)

All tables remain grade-namespaced (`grade_level`) to match `qr_sessions` and `handwriting_submissions`:

```sql
CREATE TABLE IF NOT EXISTS spelling_word_progress (
    grade_level INTEGER NOT NULL,
    word_id TEXT NOT NULL,
    word TEXT NOT NULL,
    mastery_level INTEGER NOT NULL DEFAULT 0,         -- 0 (Not Started) .. 5 (Mastered)
    correct_count INTEGER NOT NULL DEFAULT 0,
    incorrect_count INTEGER NOT NULL DEFAULT 0,
    current_streak INTEGER NOT NULL DEFAULT 0,
    best_streak INTEGER NOT NULL DEFAULT 0,
    effort_tokens_earned INTEGER NOT NULL DEFAULT 0,
    needs_reteach INTEGER NOT NULL DEFAULT 0,
    custom_mnemonic_text TEXT,                        -- parent/child editable memory trick
    introduced_at REAL,
    last_attempted_at REAL,
    last_correct_at REAL,
    last_incorrect_at REAL,
    next_review_at REAL,
    level_changed_at REAL,
    PRIMARY KEY (grade_level, word_id)
);

CREATE TABLE IF NOT EXISTS spelling_attempts (
    attempt_id TEXT PRIMARY KEY,
    grade_level INTEGER NOT NULL,
    word_id TEXT NOT NULL,
    word TEXT NOT NULL,
    context TEXT NOT NULL,                            -- 'warmup' | 'teaching' | 'reteach' | 'practice'
    response_mode TEXT NOT NULL,                      -- 'typing' | 'paper_photo'
    submitted_text TEXT NOT NULL,
    is_correct INTEGER NOT NULL,
    similarity_score REAL NOT NULL DEFAULT 0.0,       -- 0.0..1.0 for "Closer than last time!" delta
    improved_over_previous INTEGER NOT NULL DEFAULT 0,
    effort_tokens_awarded INTEGER NOT NULL DEFAULT 0,
    level_before INTEGER NOT NULL,
    level_after INTEGER NOT NULL,
    leveled_up INTEGER NOT NULL DEFAULT 0,
    submission_id TEXT,                               -- FK to handwriting_submissions if paper_photo
    diagnostics_json TEXT NOT NULL DEFAULT '{}',      -- letter diff, reversal flags, mnemonic shown
    created_at REAL NOT NULL,
    local_date TEXT NOT NULL                          -- 'YYYY-MM-DD' for distinct-day spacing
);

CREATE INDEX IF NOT EXISTS idx_spelling_attempts_timeline
    ON spelling_attempts(grade_level, word_id, created_at DESC);
```

### 7.3 Core Engine (`src/core/spelling_engine.py`)

A pure, testable domain service responsible for:
- `evaluate_typed_attempt(target_word, submitted_text, previous_attempts)` → correctness, letter-level diff, similarity score (`0.0`–`1.0`), and `"closer_than_last_time"` delta.
- `compute_timeline_stats(attempts, now)` → lifetime counts, recent-5 accuracy, recency-weighted score, trend (`rising` / `steady` / `slipping`), distinct correct days, and compact timeline strip.
- `apply_progression(progress, attempts, eval_result, context, now)` → deterministic next `mastery_level` (`0..5`), `next_review_at`, `leveled_up`, `stepped_back`, `needs_reteach`, `progress_to_next_level`, `effort_tokens_awarded`, and celebration/micro-celebration payload.
- `build_warmup_queue(all_words, progress_map, attempts_map, config, now)` → 3-bucket selection (`challenging`, `developing`, `confident`) with cold-start backfill and confidence-sandwich ordering.

### 7.4 Domain Events (`src/core/event_bus.py`)

Emit structured events for live UI updates and future analytics/badges:
- `spelling.attempt_recorded`
- `spelling.word_leveled_up` (carries `word`, `level_before`, `level_after`, `level_label`, `celebration_tier`)
- `spelling.word_mastered`
- `spelling.micro_celebration` (closer than last time, bounce-back retry, breakthrough, or effort token earned)
- `spelling.reteach_triggered` (triggers Mnemonic Workshop when repeatedly missed)

### 7.5 HTTP API Endpoints (`src/server.py`)

| Endpoint | Method | Purpose |
| :--- | :---: | :--- |
| `/api/spelling/words` | `GET` | List all spelling words for active grade with current level (0–5), counts, effort tokens, mnemonic, and timeline summary |
| `/api/spelling/words` | `POST` | Add a parent/custom or school-imported spelling word to the active grade |
| `/api/spelling/words/<word_id>/mnemonic` | `PATCH` | Save or update a custom mnemonic / memory trick for a word |
| `/api/spelling/words/<word_id>/timeline` | `GET` | Detailed attempt timeline + recency analytics for one word |
| `/api/spelling/warmup` | `POST` | Generate a balanced 3-bucket warmup queue (returns bucket labels & word metadata) |
| `/api/spelling/attempt` | `POST` | Record a typed spelling attempt, update progression, return feedback + level-up / micro-celebration payload |
| `/api/spelling/paper-session` | `POST` | Create a QR paper-photo session for a spelling word (links evaluation directly into `spelling_attempts`) |
| `/api/spelling/teach/<word_id>` | `GET` | Fetch teaching card data (phonics chunks, tip, mnemonic/contrast card, read-aloud text, example sentence) |

### 7.6 UI Additions (`src/ui/static/`)

Add a clean navigation tab bar to the desktop workbench (`Handwriting Lab` | `Spelling Warmup & Teach` | `Word Ladder & Timeline`):
- **Spelling Warmup & Teach tab**:
  - Toggle between **Typing** and **Paper Photo (QR)** mode.
  - **Teach & Mnemonic Workshop card** with phonics chunk highlights, visual mnemonic spotlight (e.g., highlighting `i` in `their` vs `there`), audio read-aloud, guided copy, and recall check.
  - **Warmup mode** runner showing bucket progress pills (e.g., *Word 2 of 6*), Effort Token counter, gentle letter diff + **"Closer Than Last Time!"** micro-celebrations, step-progress meter, and **Level-Up Celebration modal/banner**.
- **Word Ladder & Timeline tab**:
  - 5-tier active visual board (`Level 1` → `Level 5`) plus a collapsible **Level 0 (Not Started)** tray for upcoming school words.
  - Clicking any word opens its **Tracker & Timeline Drawer**: total correct vs. incorrect, recency trend badge (`Rising` / `Steady` / `Slipping`), recent attempt dots, editable mnemonic field, and chronological attempt log.
  - "+ Add Custom Word" form for parents to add weekly school spelling lists.

---

## 8. Implementation & Verification Plan (Once Approved)

1. **Curriculum & School Word Import**: Plug in your existing 5-tier names/rules, import Alison Thomas's school spelling words from Gmail into Grade 1 `spelling-words.json` (with curated mnemonics for rule exceptions like `their`, `said`, `says`), add `spelling-bank.schema.json`, and update `lesson-plan.json` + `curriculum_loader.py`.
2. **Persistence & Engine**: Add SQLite tables/methods in `database.py` and implement `src/core/spelling_engine.py`.
3. **API & Paper Integration**: Wire `/api/spelling/*` endpoints in `server.py` and hook `paper_photo` evaluations into `spelling_attempts` + handwriting reversal remediation.
4. **Desktop UI**: Add Spelling Warmup, Teaching & Mnemonic Workshop, Level-Up & Micro-Celebration UI, Effort Tokens, and Word Ladder + Timeline views in `src/ui/static/`.
5. **Automated Tests**:
   - Unit tests for Level 0–5 promotion, distinct-day spacing, recency weighting, gentle step-back, similarity-delta ("closer than last time"), effort tokens, mnemonic triggers, and 3-bucket warmup selection.
   - Integration tests for `/api/spelling/warmup`, `/api/spelling/attempt`, custom mnemonics, timeline persistence, and QR paper-photo spelling submission end-to-end.
