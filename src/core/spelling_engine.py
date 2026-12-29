"""Pure domain engine for Spelling Repetition, Teaching, Mnemonics, and 6-Level Progression."""

from __future__ import annotations

import difflib
import re
import time
from datetime import datetime
from typing import Any

SECONDS_PER_DAY = 86400.0

# Single configurable 6-level progression table (Level 0 = Not Started, Levels 1..5 = 5 active tiers).
# Custom 5-tier names or thresholds can be swapped in directly here or passed via `tiers=`.
DEFAULT_TIERS: dict[int, dict[str, Any]] = {
    0: {
        "level": 0,
        "key": "not_started",
        "label": "Not Started",
        "short_label": "New",
        "review_interval_days": 0.0,
        "cooldown_hours": 0.0,
        "tier_weight": 0.0,
        "celebration_tier": "none",
        "promote_rule": {
            "min_streak": 1,
            "recent_window": 1,
            "min_recent_correct": 1,
            "min_distinct_days": 0,
            "distinct_days_since_level_change": False,
            "min_recent_days_window": 0,
        },
    },
    1: {
        "level": 1,
        "key": "tier_1",
        "label": "Tier 1 (Starting)",
        "short_label": "Starting",
        "review_interval_days": 1.0,
        "cooldown_hours": 2.0,
        "tier_weight": 25.0,
        "celebration_tier": "first_step",
        "promote_rule": {
            "min_streak": 2,
            "recent_window": 3,
            "min_recent_correct": 2,
            "min_distinct_days": 0,
            "distinct_days_since_level_change": False,
            "min_recent_days_window": 0,
        },
    },
    2: {
        "level": 2,
        "key": "tier_2",
        "label": "Tier 2 (Building)",
        "short_label": "Building",
        "review_interval_days": 2.5,
        "cooldown_hours": 6.0,
        "tier_weight": 22.0,
        "celebration_tier": "bronze",
        "promote_rule": {
            "min_streak": 2,
            "recent_window": 4,
            "min_recent_correct": 3,
            "min_distinct_days": 2,
            "distinct_days_since_level_change": False,
            "min_recent_days_window": 0,
        },
    },
    3: {
        "level": 3,
        "key": "tier_3",
        "label": "Tier 3 (Getting Strong)",
        "short_label": "Strong",
        "review_interval_days": 6.0,
        "cooldown_hours": 12.0,
        "tier_weight": 16.0,
        "celebration_tier": "silver",
        "promote_rule": {
            "min_streak": 2,
            "recent_window": 4,
            "min_recent_correct": 3,
            "min_distinct_days": 2,
            "distinct_days_since_level_change": True,
            "min_recent_days_window": 0,
        },
    },
    4: {
        "level": 4,
        "key": "tier_4",
        "label": "Tier 4 (Almost Mastered)",
        "short_label": "Almost",
        "review_interval_days": 12.0,
        "cooldown_hours": 24.0,
        "tier_weight": 10.0,
        "celebration_tier": "gold",
        "promote_rule": {
            "min_streak": 3,
            "recent_window": 5,
            "min_recent_correct": 4,
            "min_distinct_days": 3,
            "distinct_days_since_level_change": False,
            "min_recent_days_window": 14,
        },
    },
    5: {
        "level": 5,
        "key": "tier_5",
        "label": "Tier 5 (Mastered)",
        "short_label": "Mastered",
        "review_interval_days": 25.0,
        "cooldown_hours": 48.0,
        "tier_weight": 6.0,
        "celebration_tier": "mastered",
        "promote_rule": None,
    },
}

EFFORT_TOKEN_REWARDS: dict[str, int] = {
    "correct_word": 1,
    "handwriting_bonus": 1,
    "level_up": 1,
    "word_mastered": 2,
    "challenging_word": 1,
    "bounce_back_retry": 1,
    "breakthrough": 1,
    "closer_than_last_time": 1,
    "mnemonic_exploration": 1,
    "warmup_completion": 2,
}

DEFAULT_WARMUP_CONFIG: dict[str, Any] = {
    "total_words": 12,
    "lesson_size": 10,
    "mix": {
        "challenging": 4,
        "developing": 4,
        "confident": 4,
    },
    "default_input_mode": "typing",
}

DEFAULT_INPUT_POLICY_CONFIG: dict[str, Any] = {
    "target_typing_ratio": 0.30,
    "max_typing_ratio": 0.40,
    "handwriting_only_min_level": 4,
}

# Parent-friendly educational guide for every Blast Foundations unit (Units 1–25 + Extras).
UNIT_EDUCATIONAL_GUIDE: dict[str, dict[str, Any]] = {
    "Blast Unit 1: Early Heart Words": {
        "rule_summary": "High-frequency sight & starter words",
        "background": (
            "Introduces the earliest everyday words children see on every page so they can read and write "
            "complete sentences right away. At home, point out any tricky vowel sounds (like 'o' saying /oh/ in 'go' and 'so')."
        ),
        "parent_steps": [
            "Say the word in a short sentence first so the meaning feels familiar.",
            "Point out the regular letter sounds first, then spotlight the one 'heart' part to remember by sight.",
            "Have your child spell the word out loud once while looking, then write it from memory.",
        ],
        "watch_out_for": "Guessing from the first letter alone instead of checking every letter in short 2–3 letter words.",
    },
    "Blast Unit 2: Short a CVC": {
        "rule_summary": "Consonant–short a–consonant (/ă/)",
        "background": (
            "Builds foundational phoneme-to-letter mapping with predictable 3-letter short 'a' words (man, bat, sat). "
            "Encourage stretching out all three sounds slowly—/m/–/ă/–/n/—and watch for b/d reversals on 'bat'."
        ),
        "parent_steps": [
            "Have your child tap 3 fingers—one for each sound (/b/ – /ă/ – /t/).",
            "Ask which letter makes the middle /ă/ sound (like the start of 'apple').",
            "After writing, have them slide a finger underneath and blend the letters back together.",
        ],
        "watch_out_for": "Reversing 'b' and 'd' on words like 'bat' or mixing up short /ă/ with short /ĕ/.",
    },
    "Blast Unit 3: Short i & Short a Blends": {
        "rule_summary": "Short i (/ĭ/) and final consonant blends",
        "background": (
            "Expands from 3-sound CVC words into 4-sound words with final blends like -ft and -st (raft, fast, fist). "
            "Many first graders drop the first consonant of an ending blend—have your child tap each individual sound."
        ),
        "parent_steps": [
            "Say the word slowly and tap 4 fingers—making sure BOTH ending blend sounds get a tap (e.g., /f/–/ĭ/–/s/–/t/).",
            "Contrast a 3-sound base with the 4-sound blend (e.g., 'fit' vs. 'fist') so the extra consonant stands out.",
            "Have your child read back what they wrote letter by letter to catch any dropped blend sound.",
        ],
        "watch_out_for": "Dropping the first letter of an ending blend (writing 'fat' for 'fast' or 'rat' for 'raft').",
    },
    "Blast Unit 4: Digraph sh & Short Vowels": {
        "rule_summary": "Two letters (s + h) making one /sh/ sound",
        "background": (
            "Teaches that a consonant digraph uses two letters working together as a single sound unit (/sh/ in dish, fish). "
            "Remind your child that 'sh' gets one sound tap, unlike blends where each letter keeps its own sound."
        ),
        "parent_steps": [
            "Hold a finger to your lips for the quiet /sh/ sound and remind them: 's and h team up for /sh/.'",
            "Tap the sounds using ONE tap for 'sh' (e.g., /d/ – /ĭ/ – /sh/ = 3 taps, 4 letters).",
            "Ask whether /sh/ is at the beginning or the end before they start writing.",
        ],
        "watch_out_for": "Writing just 's' or 'h' instead of the full 'sh' team, or swapping 'sh' with 'ch'.",
    },
    "Blast Unit 5: Short u CVC & Digraph sh": {
        "rule_summary": "Short u (/ŭ/) in closed syllables",
        "background": (
            "Strengthens short 'u' discrimination (hum, gum, hug, sun), which young spellers often confuse with short 'o' or 'a'. "
            "Listen for a relaxed, quick /ŭ/ sound in the middle of each word."
        ),
        "parent_steps": [
            "Cue the short /ŭ/ sound with 'up' (pointing up) so it feels distinct from /ŏ/ ('octopus').",
            "Tap each sound together (/h/ – /ŭ/ – /m/) before spelling aloud.",
            "Have your child check the middle vowel by reading their written word back out loud.",
        ],
        "watch_out_for": "Substituting 'o' or 'a' for short 'u' (writing 'hom' for 'hum' or 'son' for 'sun').",
    },
    "Blast Unit 6: Digraphs th & sh": {
        "rule_summary": "Digraph th (voiced & unvoiced) and sh",
        "background": (
            "Introduces the 'th' digraph at both the start and end of words (thin, thud, moth, bath, math). "
            "Have your child feel their tongue gently tap their teeth for /th/ so it stays distinct from /f/ or /d/."
        ),
        "parent_steps": [
            "Have your child notice their tongue gently touching their top teeth for /th/ (unlike /f/ which uses lip + teeth).",
            "Remind them 'th' is a 2-letter team that gets ONE sound tap (/m/ – /ŏ/ – /th/).",
            "Listen for whether /th/ comes at the start ('thin') or end ('bath', 'math').",
        ],
        "watch_out_for": "Spelling /th/ as 'f' or 'd' (e.g., 'baf' for 'bath' or 'dis' for 'this').",
    },
    "Blast Unit 7: Short e, Blends & Digraph sh": {
        "rule_summary": "Short e (/ĕ/) with blends and digraphs",
        "background": (
            "Targets short 'e' (jet, next, kept), the trickiest short vowel for Grade 1 ears to separate from short 'i'. "
            "Combining short vowels with blends (cloth, kept) builds stamina for longer single-syllable words."
        ),
        "parent_steps": [
            "Cue short /ĕ/ with 'edge' or 'elephant' and contrast it briefly with short /ĭ/ ('itch') if they hesitate.",
            "Tap every sound cleanly, especially on 4-sound blends like 'kept' (/k/–/ĕ/–/p/–/t/) and 'cloth' (/k/–/l/–/ŏ/–/th/).",
            "For 'next', remind them the letter 'x' makes the two sounds /k/+/s/ together before 't'.",
        ],
        "watch_out_for": "Confusing short 'e' and short 'i' (writing 'jit' for 'jet'), or dropping the 't' at the end of 'kept'/'next'.",
    },
    "Blast Unit 8: Digraphs wh & ch": {
        "rule_summary": "Digraphs ch (/ch/) and question-word wh",
        "background": (
            "Introduces 'ch' (chop, chin, inch) and 'wh' (whip, when, whiz), highlighting that question words often start with 'wh'. "
            "Watch for the quiet 'h' after 'w'—spelling aloud helps lock in 'w-h'."
        ),
        "parent_steps": [
            "Cue 'ch' like a choo-choo train (/ch/ in chop, chin, inch) and 'wh' as the breezy question-word team (when, whip).",
            "Have your child say the letters 'w-h' out loud together so the silent 'h' sticks in memory.",
            "Check letter orientation on 'p' in 'whip' and 'chop'.",
        ],
        "watch_out_for": "Forgetting the silent 'h' in 'wh' words (writing 'wen' for 'when' or 'wip' for 'whip').",
    },
    "Blast Unit 9: Digraph -ck": {
        "rule_summary": "Use -ck for /k/ right after one short vowel",
        "background": (
            "Teaches one of English's most reliable spelling rules: at the end of a 1-syllable word right after a single short vowel, "
            "the /k/ sound is spelled 'c-k' (sick, neck, sock, check). Ask: 'Is the vowel right before /k/ short?'"
        ),
        "parent_steps": [
            "Ask two quick rule questions: 'Is it 1 syllable? Does it have 1 short vowel right before /k/?'",
            "If both answers are yes, use the '-ck' team at the end (sick, neck, pick, sock, check)!",
            "Contrast 'pick' vs. 'peck' aloud so they hear short /ĭ/ vs. short /ĕ/ clearly.",
        ],
        "watch_out_for": "Writing only 'c' or only 'k' at the end (e.g., 'sok' instead of 'sock'), or reversing 'p' on 'pick'/'peck'.",
    },
    "Blast Unit 10: Trigraphs -tch & -dge": {
        "rule_summary": "Use -tch (/ch/) and -dge (/j/) after a short vowel",
        "background": (
            "Extends the short-vowel protection rule to three-letter trigraphs: right after one short vowel, spell /ch/ as '-tch' "
            "(fetch, catch, pitch) and /j/ as '-dge' (edge, fudge, bridge). The quiet 't' and 'd' act as guards for the short vowel."
        ),
        "parent_steps": [
            "Listen for a single short vowel right before /ch/ or /j/ at the end of the word.",
            "Call the quiet 't' in '-tch' and quiet 'd' in '-dge' the 'short-vowel bodyguard' that keeps the vowel short!",
            "Have your child spell the 3-letter team aloud in one smooth rhythm ('t-c-h' / 'd-g-e').",
        ],
        "watch_out_for": "Leaving out the silent 't' or 'd' (writing 'fech' for 'fetch' or 'fuge' for 'fudge').",
    },
    "Blast Unit 11: Double Trouble (ff, ll, ss)": {
        "rule_summary": "Double f, l, or s after a single short vowel",
        "background": (
            "Teaches the FLOSS / 'Double Trouble' rule: in a 1-syllable word with one short vowel ending in /f/, /l/, or /s/, "
            "double the final letter (huff, bill, boss, grass). Watch for b/p reversals on 'bill' and 'pill'."
        ),
        "parent_steps": [
            "Count the syllables together (just 1) and check that the vowel is short.",
            "Ask: 'Does it end in /f/, /l/, or /s/ right after that short vowel?' If yes, double the last letter (Double Trouble)!",
            "Have them say the doubled letters aloud ('b-o-s-s') before writing.",
        ],
        "watch_out_for": "Forgetting to double the final consonant ('bos' for 'boss', 'huf' for 'huff') or flipping b/p on 'bill'/'pill'.",
    },
    "Blast Unit 12: Short Vowel Spelling Rules": {
        "rule_summary": "Mixed review of -ck, -tch, and Double Trouble",
        "background": (
            "Brings together all short-vowel ending rules (-ck, -tch, -ff/-ll/-ss) in one set (batch, chill, staff, lick, sketch) "
            "so children choose the right spelling pattern from sound alone instead of guessing."
        ),
        "parent_steps": [
            "Before spelling, ask which ending sound they hear: /k/ (-ck), /ch/ (-tch), or /f, l, s/ (Double Trouble).",
            "Watch for 2-sound blends at the start of words like 'staff' (st-) and 'sketch' (sk-).",
            "Celebrate when they name the rule themselves ('short vowel + /ch/ = -tch!').",
        ],
        "watch_out_for": "Mixing up '-tch' and '-ch' or forgetting the 'k' in 'sk-' on 'sketch'.",
    },
    "Blast Unit 13: 2-Sound Blends": {
        "rule_summary": "Two consonants keeping both sounds (cl, fl, sn, mp, st)",
        "background": (
            "Builds fluency with initial and final 2-sound consonant blends (clap, flip, snip, soft, thump, press). "
            "Have your child say each consonant sound clearly—blends get two separate taps, not one."
        ),
        "parent_steps": [
            "Stretch out the blend slowly so your child hears BOTH consonant sounds (/k/–/l/ in 'clap', /m/–/p/ in 'thump').",
            "Tap one finger per sound (4 taps for 'clap', 'flip', 'snip', 'soft', 'thump').",
            "On 'press', spot BOTH the opening blend 'pr-' and the Double Trouble '-ss' ending!",
        ],
        "watch_out_for": "Dropping the second letter of an opening blend ('cap' for 'clap') or the 'm' before 'p' in 'thump'.",
    },
    "Blast Unit 14: Two-Syllable Closed Words": {
        "rule_summary": "Break big words into two short-vowel chunks",
        "background": (
            "A major Grade 1 milestone: decoding and spelling 2-syllable words made of two closed short-vowel syllables "
            "(cab-in, den-tist, hab-it, rad-ish, plas-tic). Encourage clapping and spelling one syllable at a time!"
        ),
        "parent_steps": [
            "Clap or tap the two syllables together first (e.g., plas-tic, den-tist, cab-in).",
            "Have your child spell the first syllable aloud, pause briefly, then spell the second syllable.",
            "Read the whole word back together to check every chunk—remind them 2-syllable words like 'plastic' and 'public' end in 'c', not '-ck'!",
        ],
        "watch_out_for": "Dropping a middle consonant when blending 2 syllables, or writing '-ck' instead of '-c' on 'plastic'/'public'.",
    },
    "Blast Unit 15: Spelling Two-Syllable Closed Words": {
        "rule_summary": "Encode 2-syllable closed words chunk by chunk",
        "background": (
            "Deepens multisyllabic spelling with compound and closed-syllable words (pic-nic, sun-set, cac-tus, mag-net) "
            "plus essential heart words (would, make, like). Clap the two beats first, then spell each beat."
        ),
        "parent_steps": [
            "Clap the two syllables and draw an invisible line between them (pic | nic, sun | set, mag | net).",
            "Spell syllable 1 completely before even thinking about syllable 2—this keeps long words stress-free!",
            "For 'would', use the cheerful 'O U Lucky Duck' chant for the silent 'l' in '-ould'.",
        ],
        "watch_out_for": "Skipping the middle consonant between syllables (e.g., 'manet' for 'magnet') or forgetting the silent 'l' in 'would'.",
    },
    "Blast Unit 16: Open Syllables (1-Syllable)": {
        "rule_summary": "An open vowel at the end says its long name",
        "background": (
            "Introduces open syllables—when no consonant closes the vowel in, the vowel says its long name (hi, flu, pro), "
            "and 'y' at the end of a short word says long /igh/ (why, fly, sky, try)."
        ),
        "parent_steps": [
            "Explain the 'open door' idea: when no consonant closes the door behind a vowel, the vowel shouts its own name (hi, flu, pro)!",
            "Teach that in tiny 1-syllable words ending with the /igh/ sound, 'y' is the superhero letter (why, fly, sky, try).",
            "For 'look', point out the two 'o's acting like a pair of eyes.",
        ],
        "watch_out_for": "Writing 'i' instead of 'y' at the end of 'fly'/'sky'/'try', or forgetting the 'h' in 'why'.",
    },
    "Blast Unit 17: R-Controlled /or/ & Open-Closed 2-Syllable": {
        "rule_summary": "Bossy r makes 'or' say /or/; open + closed syllables",
        "background": (
            "Introduces r-controlled 'or' (corn, fork, storm) alongside 2-syllable words combining an open first syllable "
            "with a closed second syllable (ro-bot, mu-sic). Remind your child that 'r' changes the vowel's sound."
        ),
        "parent_steps": [
            "Introduce 'Bossy r': when 'r' stands right behind 'o', they team up to say /or/ (corn, fork, storm, horn, short).",
            "For 2-syllable words like 'ro-bot' and 'mu-sic', clap the two beats and point out the long open first syllable ('ro', 'mu').",
            "On 'where', spotlight the word 'here' hiding inside because it asks for a place.",
        ],
        "watch_out_for": "Writing just 'r' without the 'o' (e.g., 'crn' for 'corn') or confusing 'where' with 'were'.",
    },
    "Blast Unit 18: R-Controlled /ar/ & Schwa": {
        "rule_summary": "Bossy r makes 'ar' say /ar/; relaxed schwa vowels",
        "background": (
            "Teaches r-controlled 'ar' (car, star, park, shark) and introduces schwa—the soft /uh/ sound an unstressed vowel "
            "makes in 2-syllable words (sal-ad, wag-on). Saying a 'spelling voice' (wag-ON) helps kids remember the letter."
        ),
        "parent_steps": [
            "Have fun with the pirate /ar/ sound for 'a-r' (car, star, park, shark, farm)—always write BOTH 'a' and 'r'!",
            "For schwa words ('salad', 'wagon'), use a playful robot 'spelling voice' (sal-AD, wag-ON) so the quiet vowel becomes clear.",
            "Contrast 'here' (place) vs. 'hear' (has 'ear' inside) and watch 'saw' vs. 'was'.",
        ],
        "watch_out_for": "Writing 'u' for the schwa vowel ('wagun' for 'wagon') or reversing 'saw' as 'was'.",
    },
    "Blast Unit 19: Magic e (V-e) & R-Controlled /er/": {
        "rule_summary": "Silent e jumps back to make the vowel say its name",
        "background": (
            "Introduces the Vowel-Consonant-e ('Magic e') pattern (cake, bike, home, tube, kite) and r-controlled 'er' "
            "(fern, clerk). Contrast short vs. Magic-e pairs (kit → kite) so the silent 'e' job feels unmistakable."
        ),
        "parent_steps": [
            "Have your child read a word without the 'e' first ('kit', 'tub'), then add silent 'e' ('kite', 'tube') to hear the magic!",
            "Trace an imaginary rainbow from the silent 'e' back to the vowel so it says its long name.",
            "For 'fern' and 'clerk', remind them Bossy-r 'e-r' says /er/.",
        ],
        "watch_out_for": "Forgetting the silent 'e' at the end (writing 'bik' for 'bike') or dropping the double 'tt' in 'little'.",
    },
    "Blast Unit 20: Two-Syllable Magic e (V-e) Words": {
        "rule_summary": "Combine closed syllables with Magic-e syllables",
        "background": (
            "Applies Magic e inside longer 2-syllable words (cup-cake, rep-tile, sun-shine, tad-pole, es-cape) "
            "alongside high-utility heart words (know, too, every). Have your child spell the first chunk, then add the Magic-e chunk."
        ),
        "parent_steps": [
            "Split each word into its two chunks aloud: short-vowel first chunk + Magic-e second chunk (cup + cake, rep + tile).",
            "Check that the silent 'e' is sitting at the very end to make the second vowel long.",
            "Spotlight the silent 'k' in 'know' and the extra 'o' in 'too' ('also / extra').",
        ],
        "watch_out_for": "Forgetting the final silent 'e' on long 2-syllable words ('reptil' for 'reptile') or mixing up 'to' and 'too'.",
    },
    "Blast Unit 21: Long a & Long e Vowel Teams": {
        "rule_summary": "Vowel teams ai/ay (long a) and ee/ea (long e)",
        "background": (
            "Introduces common long-vowel teams: 'ai' in the middle (rain, train) vs. 'ay' at the end (play, stay), "
            "plus 'ee' and 'ea' for long /ee/ (tree, read, team). Position clues (middle vs. end) make choosing ai vs. ay easy!"
        ),
        "parent_steps": [
            "Use the position rule for long /ā/: 'ai' loves the middle (rain, train), while 'ay' loves the end (play, stay, day, way)!",
            "Group 'ee' words (tree, been) and 'ea' words (read, team) together so your child visually notices each vowel team.",
            "For 'people', spotlight the sneaky silent 'o' right after 'e'.",
        ],
        "watch_out_for": "Using 'ay' in the middle ('trayn') or 'ai' at the end ('plai'), or missing the silent 'o' in 'people'.",
    },
    "Blast Unit 22: Long o & Long i Vowel Teams": {
        "rule_summary": "Vowel teams oa/ow (long o) and -igh (long i)",
        "background": (
            "Covers long /o/ spelled 'oa' in the middle (boat, coat) or 'ow' at the end (snow, grow), and long /i/ spelled "
            "'-igh' with silent 'gh' (light, night, bright, right), plus the wild '-ind' family (find, kind)."
        ),
        "parent_steps": [
            "Use the same middle-vs-end clue for long /ō/: 'oa' in the middle (boat, coat) and 'ow' at the end (snow, grow)!",
            "Practice '-ight' as one 4-letter word family (light, night, bright, right) with silent 'g-h' in the middle.",
            "Remind them 'find' and 'kind' belong to the 'wild -ind' family where 'i' says its long name.",
        ],
        "watch_out_for": "Omitting the silent 'gh' in '-ight' words (writing 'nit' or 'lite' for 'night'/'light').",
    },
    "Blast Unit 23: Diphthongs (oi/oy, ou/ow) & oo": {
        "rule_summary": "Sliding vowel teams (oi/oy, ou/ow) and double oo",
        "background": (
            "Teaches gliding diphthong teams—'oi' in the middle (coin, boil) vs. 'oy' at the end (toy, joy), 'ou/ow' (cloud, brown), "
            "and both sounds of 'oo' (moon, food vs. book). Hearing the vowel glide helps kids spot these teams."
        ),
        "parent_steps": [
            "Use the middle-vs-end clue for /oy/: 'oi' goes in the middle (coin, boil) and 'oy' goes at the end (toy, joy)!",
            "Contrast the two sounds of double 'oo' aloud: long /oo/ ('moon', 'food') vs. short /oo/ ('book').",
            "On 'school', spotlight the Greek 'ch' saying /k/ plus double 'oo'.",
        ],
        "watch_out_for": "Swapping 'oi' and 'oy' positions ('coyn' for 'coin') or dropping the 'h' in 'school'.",
    },
    "Blast Unit 24: Inflectional Endings (-s, -ed, -ing)": {
        "rule_summary": "Add -ed (past), -ing (action), and -es to base words",
        "background": (
            "Shows how suffixes change tense or number while keeping the base word intact (jump → jumped/jumping, reach → reaches). "
            "Highlight that past-tense '-ed' is always spelled 'e-d' even when it sounds like /t/ in 'jumped' or 'helped'!"
        ),
        "parent_steps": [
            "Always have your child spell the base word first ('jump', 'help', 'plant', 'reach'), then snap on the suffix!",
            "Explain the big '-ed' secret: past tense is spelled 'e-d' even when it sounds like /t/ ('jumped', 'helped') or /id/ ('rented', 'planted').",
            "For 'because', chant the fun mnemonic: 'Big Elephants Can Always Understand Small Elephants!'",
        ],
        "watch_out_for": "Writing '-t' instead of '-ed' on past-tense words ('jumpt' for 'jumped', 'helpt' for 'helped').",
    },
    "Blast Unit 25: Multisyllabic & Compound Fluency": {
        "rule_summary": "Mastery of 2–3 syllable & compound Grade 1 words",
        "background": (
            "Culminating Grade 1 fluency unit combining everything learned—digraphs, blends, Magic e, vowel teams, and suffixes—"
            "into proud big words (nick-name, coast-line, rain-bow, but-ter-fly) and essential heart words (friend, together)."
        ),
        "parent_steps": [
            "Break every big word into the small words hiding inside it (nick + name, back + pack, rain + bow, to + get + her)!",
            "Celebrate how big these words look—remind your child they already know every single piece inside them.",
            "For 'friend', use the rhyme 'I will be your fri-END to the very END' and for 'always', remember just ONE 'l'.",
        ],
        "watch_out_for": "Rushing long words and dropping a syllable, or putting two 'l's in 'always' ('allways').",
    },
    "Niklas Box Extra": {
        "rule_summary": "Extra review words from Niklas's personal word box",
        "background": (
            "Additional high-value Grade 1 practice words from Niklas's personal spelling box (brush, buy, cap, end, off, pat) "
            "that reinforce blends, FLOSS doubling, and homophones."
        ),
        "parent_steps": [
            "Spot the phonics pattern before writing: blend + digraph ('brush'), Double Trouble ('off'), or heart word ('buy').",
            "On 'buy', remind them 'u' is for going to the store (contrasting with 'by').",
        ],
        "watch_out_for": "Confusing 'buy' vs. 'by', or forgetting the double 'ff' on 'off' (vs. single 'f' on 'of').",
    },
}

DIFFICULTY_ORDER: dict[str, int] = {
    "easier": 0,
    "standard": 1,
    "stretch": 2,
}

REVERSAL_PAIRS: dict[str, str] = {
    "b": "d",
    "d": "b",
    "p": "q",
    "q": "p",
    "n": "u",
    "u": "n",
    "m": "w",
    "w": "m",
}


def get_tier_info(level: int, tiers: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return metadata for a mastery level (clamped to 0..5)."""
    table = tiers or DEFAULT_TIERS
    clamped = max(0, min(5, int(level)))
    return dict(table[clamped])


def get_all_tiers(tiers: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return ordered list of all 6 tier definitions (0..5)."""
    table = tiers or DEFAULT_TIERS
    return [dict(table[lvl]) for lvl in sorted(table.keys())]


def local_date_from_timestamp(ts: float) -> str:
    """Convert a POSIX timestamp to local YYYY-MM-DD date string."""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _sort_attempts_asc(attempts: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not attempts:
        return []
    return sorted(attempts, key=lambda item: float(item.get("created_at", 0.0)))


def damerau_levenshtein_distance(a: str, b: str) -> int:
    """Compute optimal string alignment (Damerau-Levenshtein) distance with adjacent swaps."""
    len_a = len(a)
    len_b = len(b)
    if len_a == 0:
        return len_b
    if len_b == 0:
        return len_a

    dp = [[0] * (len_b + 1) for _ in range(len_a + 1)]
    for i in range(len_a + 1):
        dp[i][0] = i
    for j in range(len_b + 1):
        dp[0][j] = j

    for i in range(1, len_a + 1):
        for j in range(1, len_b + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,      # deletion
                dp[i][j - 1] + 1,      # insertion
                dp[i - 1][j - 1] + cost,  # substitution
            )
            if (
                i > 1
                and j > 1
                and a[i - 1] == b[j - 2]
                and a[i - 2] == b[j - 1]
            ):
                dp[i][j] = min(dp[i][j], dp[i - 2][j - 2] + 1)
    return dp[len_a][len_b]


def compute_similarity_score(target_word: str, submitted_text: str) -> float:
    """Compute a 0.0..1.0 letter-match similarity score combining edit distance and position overlap."""
    target = target_word.strip().lower()
    submitted = submitted_text.strip().lower()
    if not target and not submitted:
        return 1.0
    if not target or not submitted:
        return 0.0
    if target == submitted:
        return 1.0

    max_len = max(len(target), len(submitted))
    edit_dist = damerau_levenshtein_distance(target, submitted)
    edit_sim = max(0.0, 1.0 - (edit_dist / max_len))

    pos_matches = sum(1 for ch_t, ch_s in zip(target, submitted) if ch_t == ch_s)
    pos_sim = pos_matches / max_len

    blended = 0.65 * edit_sim + 0.35 * pos_sim
    return round(max(0.0, min(1.0, blended)), 4)


def compute_letter_diff(target_word: str, submitted_text: str) -> list[dict[str, Any]]:
    """Build a gentle, letter-by-letter comparison list for UI rendering."""
    target = target_word.strip().lower()
    submitted = submitted_text.strip().lower()
    matcher = difflib.SequenceMatcher(a=target, b=submitted)
    diff: list[dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for ch in target[i1:i2]:
                diff.append({"target": ch, "submitted": ch, "status": "match"})
        elif tag == "replace":
            t_seg = target[i1:i2]
            s_seg = submitted[j1:j2]
            max_seg = max(len(t_seg), len(s_seg))
            for k in range(max_seg):
                t_ch = t_seg[k] if k < len(t_seg) else None
                s_ch = s_seg[k] if k < len(s_seg) else None
                status = "replace" if (t_ch is not None and s_ch is not None) else ("missing" if s_ch is None else "extra")
                diff.append({"target": t_ch, "submitted": s_ch, "status": status})
        elif tag == "delete":
            for ch in target[i1:i2]:
                diff.append({"target": ch, "submitted": None, "status": "missing"})
        elif tag == "insert":
            for ch in submitted[j1:j2]:
                diff.append({"target": None, "submitted": ch, "status": "extra"})
    return diff


def _detect_adjacent_transposition(target: str, submitted: str) -> tuple[str, str] | None:
    if len(target) != len(submitted):
        return None
    diffs = [i for i in range(len(target)) if target[i] != submitted[i]]
    if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
        i, j = diffs
        if target[i] == submitted[j] and target[j] == submitted[i]:
            return (target[i], target[j])
    return None


def evaluate_typed_attempt(
    target_word: str,
    submitted_text: str,
    previous_attempts: list[dict[str, Any]] | None = None,
    *,
    word_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a typed spelling attempt deterministically with letter diff, similarity, and delta."""
    clean_target = target_word.strip().lower()
    clean_submitted = submitted_text.strip()
    norm_submitted = clean_submitted.lower()
    is_correct = norm_submitted == clean_target and len(clean_target) > 0
    similarity = compute_similarity_score(clean_target, norm_submitted)
    letter_diff = compute_letter_diff(clean_target, norm_submitted)
    matched_letters = sum(1 for item in letter_diff if item["status"] == "match")

    sorted_prev = _sort_attempts_asc(previous_attempts)
    last_prev = sorted_prev[-1] if sorted_prev else None
    prev_sim: float | None = None
    if last_prev is not None:
        if "similarity_score" in last_prev and last_prev["similarity_score"] is not None:
            prev_sim = float(last_prev["similarity_score"])
        else:
            prev_sim = compute_similarity_score(clean_target, str(last_prev.get("submitted_text", "")))

    prev_was_miss = bool(last_prev is not None and not last_prev.get("is_correct", False))
    closer_than_last_time = bool(
        not is_correct
        and prev_was_miss
        and prev_sim is not None
        and similarity > prev_sim + 0.01
    )
    # Only flag closer/improved on a miss that beat the previous miss;
    # correct recalls earn Bounce-Back / Breakthrough / Level-Up instead.
    improved_over_previous = closer_than_last_time

    # Check if child remembered any mnemonic spotlight letters
    mnemonic = (word_meta or {}).get("mnemonic") or {}
    highlight_chars = [str(c).lower() for c in mnemonic.get("highlight_chars", []) if c]
    remembered_highlight_chars = [ch for ch in highlight_chars if ch in norm_submitted]

    hints: list[str] = []
    if not is_correct:
        swap = _detect_adjacent_transposition(clean_target, norm_submitted)
        if swap:
            hints.append(f"So close! Swap '{swap[1]}' and '{swap[0]}' so it goes '{swap[0]}{swap[1]}'.")
        # Check common reversal swaps (b/d, p/q)
        for item in letter_diff:
            t_ch = item["target"]
            s_ch = item["submitted"]
            if t_ch and s_ch and REVERSAL_PAIRS.get(t_ch) == s_ch:
                hints.append(f"Watch out for '{t_ch}' vs '{s_ch}' — check which way '{t_ch}' faces!")
                break
        if closer_than_last_time:
            msg = f"Getting closer! You matched {matched_letters} of {len(clean_target)} letters — better than last time!"
            if remembered_highlight_chars:
                joined = ", ".join(f"'{c}'" for c in remembered_highlight_chars)
                msg += f" And you remembered {joined}!"
            hints.insert(0, msg)

    return {
        "target_word": clean_target,
        "submitted_text": clean_submitted,
        "is_correct": is_correct,
        "similarity_score": similarity,
        "matched_letters": matched_letters,
        "total_letters": len(clean_target),
        "previous_similarity_score": prev_sim,
        "closer_than_last_time": closer_than_last_time,
        "improved_over_previous": improved_over_previous,
        "letter_diff": letter_diff,
        "remembered_highlight_chars": remembered_highlight_chars,
        "hints": hints,
    }


def compute_timeline_stats(
    attempts: list[dict[str, Any]],
    now: float | None = None,
    *,
    mastery_level: int = 0,
    level_changed_at: float | None = None,
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute lifetime, recent-window, recency-weighted, distinct-day, and dot-strip analytics."""
    current_ts = time.time() if now is None else float(now)
    ordered = _sort_attempts_asc(attempts)
    total = len(ordered)
    correct_count = sum(1 for a in ordered if a.get("is_correct"))
    incorrect_count = total - correct_count
    lifetime_accuracy = round(correct_count / total, 4) if total else 0.0

    last_5 = ordered[-5:]
    last_5_correct = sum(1 for a in last_5 if a.get("is_correct"))
    last_5_accuracy = round(last_5_correct / len(last_5), 4) if last_5 else 0.0

    cutoff_14d = current_ts - (14.0 * SECONDS_PER_DAY)
    last_14d = [a for a in ordered if float(a.get("created_at", 0.0)) >= cutoff_14d]
    last_14d_correct = sum(1 for a in last_14d if a.get("is_correct"))
    last_14d_accuracy = round(last_14d_correct / len(last_14d), 4) if last_14d else 0.0

    # Recency-weighted score (0.0..1.0): exponential decay over reverse order * gentle age decay
    recency_score = 0.0
    if total > 0:
        weighted_hits = 0.0
        weighted_total = 0.0
        for idx, attempt in enumerate(reversed(ordered)):
            order_weight = 0.72 ** idx
            age_days = max(0.0, (current_ts - float(attempt.get("created_at", current_ts))) / SECONDS_PER_DAY)
            time_weight = 0.96 ** min(age_days, 60.0)
            w = order_weight * time_weight
            weighted_total += w
            if attempt.get("is_correct"):
                weighted_hits += w
        recency_score = round(weighted_hits / weighted_total, 4) if weighted_total > 0 else 0.0

    # Distinct local calendar days with correct recalls
    correct_days: set[str] = set()
    correct_days_since_level: set[str] = set()
    correct_days_14d: set[str] = set()
    for a in ordered:
        if not a.get("is_correct"):
            continue
        ts = float(a.get("created_at", current_ts))
        day_str = str(a.get("local_date") or local_date_from_timestamp(ts))
        correct_days.add(day_str)
        if level_changed_at is None or ts > float(level_changed_at):
            correct_days_since_level.add(day_str)
        if ts >= cutoff_14d:
            correct_days_14d.add(day_str)

    # Trend indicator: 'rising' | 'steady' | 'slipping'
    tier = get_tier_info(mastery_level, tiers)
    target_interval = float(tier.get("review_interval_days", 0.0))
    trend = "steady"
    if total > 0:
        last_ts = float(ordered[-1].get("created_at", current_ts))
        age_since_last_days = max(0.0, (current_ts - last_ts) / SECONDS_PER_DAY)
        recent_slice = ordered[-3:]
        older_slice = ordered[:-3]
        recent_acc = sum(1 for a in recent_slice if a.get("is_correct")) / len(recent_slice)
        older_acc = (
            sum(1 for a in older_slice if a.get("is_correct")) / len(older_slice)
            if older_slice
            else None
        )
        latest_is_miss = not ordered[-1].get("is_correct")

        if mastery_level >= 1 and target_interval > 0 and age_since_last_days > (2.0 * target_interval):
            trend = "slipping"
        elif latest_is_miss and (
            (older_acc is not None and recent_acc < older_acc - 0.05)
            or (mastery_level >= 2)
            or (correct_count >= 2)
        ):
            trend = "slipping"
        elif older_acc is not None and recent_acc < older_acc - 0.15:
            trend = "slipping"
        elif older_acc is not None and recent_acc > older_acc + 0.05:
            trend = "rising"
        elif total >= 2 and all(a.get("is_correct") for a in ordered[-2:]) and incorrect_count > 0:
            trend = "rising"
        else:
            trend = "steady"

    # Compact timeline dots (last 8 attempts, oldest -> newest)
    dot_window = ordered[-8:]
    timeline_dots = [
        {
            "attempt_id": a.get("attempt_id"),
            "is_correct": bool(a.get("is_correct")),
            "symbol": "●" if a.get("is_correct") else "○",
            "local_date": str(a.get("local_date") or local_date_from_timestamp(float(a.get("created_at", current_ts)))),
            "created_at": float(a.get("created_at", current_ts)),
            "similarity_score": float(a.get("similarity_score", 1.0 if a.get("is_correct") else 0.0)),
            "submitted_text": str(a.get("submitted_text", "")),
        }
        for a in dot_window
    ]
    timeline_strip = " ".join(dot["symbol"] for dot in timeline_dots)

    return {
        "correct_count": correct_count,
        "incorrect_count": incorrect_count,
        "total_attempts": total,
        "lifetime_accuracy": lifetime_accuracy,
        "last_5_attempts": len(last_5),
        "last_5_correct": last_5_correct,
        "last_5_accuracy": last_5_accuracy,
        "last_14d_attempts": len(last_14d),
        "last_14d_correct": last_14d_correct,
        "last_14d_accuracy": last_14d_accuracy,
        "recency_score": recency_score,
        "trend": trend,
        "distinct_correct_days": len(correct_days),
        "distinct_correct_days_since_level_change": len(correct_days_since_level),
        "distinct_correct_days_last_14d": len(correct_days_14d),
        "timeline_dots": timeline_dots,
        "timeline_strip": timeline_strip,
    }


def compute_progress_to_next_level(
    mastery_level: int,
    current_streak: int,
    timeline_stats: dict[str, Any],
    recent_attempts_asc: list[dict[str, Any]],
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute visible progress-to-next-level meter so every correct recall moves the needle."""
    tier = get_tier_info(mastery_level, tiers)
    rule = tier.get("promote_rule")
    if not rule or mastery_level >= 5:
        return {
            "current_level": mastery_level,
            "next_level": None,
            "next_level_label": None,
            "is_max_level": True,
            "hits_current": 1,
            "hits_required": 1,
            "streak_current": current_streak,
            "streak_required": 0,
            "days_current": int(timeline_stats.get("distinct_correct_days", 0)),
            "days_required": 0,
            "percent": 100,
            "summary_text": "Mastered! Keep refreshing for Gold Star bonuses!",
        }

    next_level = mastery_level + 1
    next_tier = get_tier_info(next_level, tiers)
    next_label = next_tier["label"]

    recent_window = int(rule["recent_window"])
    min_recent_correct = int(rule["min_recent_correct"])
    min_streak = int(rule["min_streak"])
    min_days = int(rule.get("min_distinct_days", 0))
    use_since_level = bool(rule.get("distinct_days_since_level_change", False))

    window_slice = recent_attempts_asc[-recent_window:] if recent_window > 0 else []
    recent_hits = sum(1 for a in window_slice if a.get("is_correct"))
    days_current = int(
        timeline_stats["distinct_correct_days_since_level_change"]
        if use_since_level
        else timeline_stats["distinct_correct_days"]
    )

    # Combine normalized sub-goals for progress bar percentage
    parts: list[float] = []
    if min_recent_correct > 0:
        parts.append(min(1.0, recent_hits / min_recent_correct))
    if min_streak > 0:
        parts.append(min(1.0, current_streak / min_streak))
    if min_days > 0:
        parts.append(min(1.0, days_current / min_days))
    percent = int(round((sum(parts) / len(parts)) * 100)) if parts else 0
    percent = min(99, percent)  # Only 100% once promoted

    hits_needed = max(0, min_recent_correct - recent_hits)
    streak_needed = max(0, min_streak - current_streak)
    days_needed = max(0, min_days - days_current)

    if hits_needed == 0 and streak_needed == 0 and days_needed > 0:
        day_word = "day" if days_needed == 1 else "days"
        summary = f"Nailed it! Spell it right on {days_needed} more {day_word} to jump to {next_label}!"
    elif streak_needed > 0 and hits_needed == 0:
        hit_word = "more in a row" if streak_needed == 1 else "more in a row"
        summary = f"Almost there! {streak_needed} {hit_word} toward {next_label}!"
    else:
        shown_hits = min(recent_hits, min_recent_correct)
        summary = f"Awesome! {shown_hits} of {min_recent_correct} hits toward {next_label}!"

    return {
        "current_level": mastery_level,
        "next_level": next_level,
        "next_level_label": next_label,
        "is_max_level": False,
        "hits_current": min(recent_hits, min_recent_correct),
        "hits_required": min_recent_correct,
        "streak_current": min(current_streak, min_streak),
        "streak_required": min_streak,
        "days_current": min(days_current, min_days) if min_days > 0 else days_current,
        "days_required": min_days,
        "percent": percent,
        "summary_text": summary,
    }


def _check_promotion(
    level: int,
    current_streak: int,
    timeline_stats: dict[str, Any],
    attempts_asc: list[dict[str, Any]],
    tiers: dict[int, dict[str, Any]] | None = None,
) -> bool:
    tier = get_tier_info(level, tiers)
    rule = tier.get("promote_rule")
    if not rule or level >= 5:
        return False

    if current_streak < int(rule["min_streak"]):
        return False

    recent_window = int(rule["recent_window"])
    min_recent_correct = int(rule["min_recent_correct"])
    recent_slice = attempts_asc[-recent_window:] if recent_window > 0 else []
    recent_correct = sum(1 for a in recent_slice if a.get("is_correct"))
    if recent_correct < min_recent_correct:
        return False

    min_days = int(rule.get("min_distinct_days", 0))
    if min_days > 0:
        use_since_level = bool(rule.get("distinct_days_since_level_change", False))
        days = int(
            timeline_stats["distinct_correct_days_since_level_change"]
            if use_since_level
            else timeline_stats["distinct_correct_days"]
        )
        if days < min_days:
            return False

    min_recent_days_window = int(rule.get("min_recent_days_window", 0))
    if min_recent_days_window > 0 and int(timeline_stats.get("distinct_correct_days_last_14d", 0)) < 1:
        return False

    return True


def apply_progression(
    progress: dict[str, Any] | None,
    attempts: list[dict[str, Any]],
    eval_result: dict[str, Any],
    context: str = "warmup",
    now: float | None = None,
    *,
    word_meta: dict[str, Any] | None = None,
    bucket: str | None = None,
    used_mnemonic: bool = False,
    is_retry: bool = False,
    response_mode: str = "typing",
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministically apply Level 0..5 promotion, gentle step-back, effort tokens, and celebrations."""
    current_ts = time.time() if now is None else float(now)
    local_date = local_date_from_timestamp(current_ts)
    prior_attempts = _sort_attempts_asc(attempts)

    grade_level = int(
        (progress or {}).get("grade_level")
        or (word_meta or {}).get("grade_level")
        or 1
    )
    word_id = str(
        (progress or {}).get("word_id")
        or (word_meta or {}).get("word_id")
        or ""
    )
    word = str(
        (progress or {}).get("word")
        or (word_meta or {}).get("word")
        or eval_result.get("target_word")
        or ""
    ).strip()

    level_before = int((progress or {}).get("mastery_level", 0))
    prev_correct = int((progress or {}).get("correct_count", 0))
    prev_incorrect = int((progress or {}).get("incorrect_count", 0))
    prev_streak = int((progress or {}).get("current_streak", 0))
    best_streak = int((progress or {}).get("best_streak", 0))
    prev_effort_tokens = int((progress or {}).get("effort_tokens_earned", 0))
    prev_needs_reteach = bool((progress or {}).get("needs_reteach", False))
    custom_mnemonic_text = (progress or {}).get("custom_mnemonic_text")
    introduced_at = (progress or {}).get("introduced_at")
    last_correct_at = (progress or {}).get("last_correct_at")
    last_incorrect_at = (progress or {}).get("last_incorrect_at")
    level_changed_at = (progress or {}).get("level_changed_at")

    is_correct = bool(eval_result.get("is_correct", False))
    similarity_score = float(eval_result.get("similarity_score", 1.0 if is_correct else 0.0))

    synthetic_attempt = {
        "is_correct": is_correct,
        "similarity_score": similarity_score,
        "submitted_text": str(eval_result.get("submitted_text", "")),
        "created_at": current_ts,
        "local_date": local_date,
        "context": context,
    }
    all_attempts_asc = prior_attempts + [synthetic_attempt]

    # Compute stats using the level_changed_at BEFORE this attempt so Tier 3 spacing checks work accurately
    stats_for_check = compute_timeline_stats(
        all_attempts_asc,
        now=current_ts,
        mastery_level=level_before,
        level_changed_at=level_changed_at,
        tiers=tiers,
    )

    level_after = level_before
    needs_reteach = prev_needs_reteach
    review_soon = False
    maintenance_refresh = False

    if is_correct:
        correct_count = prev_correct + 1
        incorrect_count = prev_incorrect
        current_streak = prev_streak + 1
        best_streak = max(best_streak, current_streak)
        last_correct_at = current_ts
        needs_reteach = False

        if level_before == 5:
            level_after = 5
            maintenance_refresh = True
        elif _check_promotion(level_before, current_streak, stats_for_check, all_attempts_asc, tiers=tiers):
            level_after = min(5, level_before + 1)

        if introduced_at is None and level_after >= 1:
            introduced_at = current_ts

        if level_after != level_before:
            level_changed_at = current_ts

        next_tier = get_tier_info(level_after, tiers)
        next_review_at = current_ts + (float(next_tier["review_interval_days"]) * SECONDS_PER_DAY)
    else:
        correct_count = prev_correct
        incorrect_count = prev_incorrect + 1
        current_streak = 0
        last_incorrect_at = current_ts

        last_2_misses = (
            len(all_attempts_asc) >= 2
            and not all_attempts_asc[-1]["is_correct"]
            and not all_attempts_asc[-2]["is_correct"]
        )
        last_3 = all_attempts_asc[-3:]
        misses_in_last_3 = sum(1 for a in last_3 if not a["is_correct"])

        if level_before == 0:
            level_after = 0
            next_review_at = current_ts
        elif level_before == 1:
            level_after = 1
            next_review_at = current_ts + (1.0 * SECONDS_PER_DAY)
            if last_2_misses:
                needs_reteach = True
        elif level_before == 2:
            if misses_in_last_3 >= 2:
                level_after = 1
                needs_reteach = True
                next_review_at = current_ts + (1.0 * SECONDS_PER_DAY)
            else:
                level_after = 2
                review_soon = True
                next_review_at = current_ts + (1.0 * SECONDS_PER_DAY)
        elif level_before == 3:
            if misses_in_last_3 >= 2:
                level_after = 2
                needs_reteach = True
                next_review_at = current_ts + (1.0 * SECONDS_PER_DAY)
            else:
                level_after = 3
                review_soon = True
                next_review_at = current_ts + (2.0 * SECONDS_PER_DAY)
        elif level_before == 4:
            # Gentle step-back: Level 4 -> Level 3 (never back to Level 1)
            level_after = 3
            review_soon = True
            next_review_at = current_ts + (2.0 * SECONDS_PER_DAY)
        else:  # level_before == 5
            if last_2_misses:
                level_after = 4
                next_review_at = current_ts + (2.0 * SECONDS_PER_DAY)
            else:
                level_after = 5
                review_soon = True
                next_review_at = current_ts + (2.0 * SECONDS_PER_DAY)

        if level_after != level_before:
            level_changed_at = current_ts

    leveled_up = level_after > level_before
    stepped_back = level_after < level_before

    # Motivation & micro-celebrations
    last_prior = prior_attempts[-1] if prior_attempts else None
    is_breakthrough = bool(is_correct and prev_incorrect >= 2 and prev_correct == 0)
    is_bounce_back = bool(
        is_correct
        and (
            is_retry
            or (
                last_prior is not None
                and not last_prior.get("is_correct", False)
                and (
                    str(last_prior.get("local_date", "")) == local_date
                    or (current_ts - float(last_prior.get("created_at", 0.0))) <= 3600.0
                )
            )
        )
    )

    was_challenging = (
        bucket == "challenging"
        or prev_needs_reteach
        or (prev_incorrect >= 2 and level_before <= 2)
    )

    closer_miss = bool(not is_correct and eval_result.get("closer_than_last_time"))
    mnemonic_bonus_eligible = bool(
        used_mnemonic and (context == "reteach" or prev_needs_reteach or prev_incorrect > 0)
    )

    effort_tokens_awarded = 0
    effort_token_reasons: list[str] = []
    earned_handwriting_bonus = bool(is_correct and str(response_mode) == "paper_photo")
    if is_correct:
        effort_tokens_awarded += EFFORT_TOKEN_REWARDS["correct_word"]
        effort_token_reasons.append("correct_word")
        if earned_handwriting_bonus:
            effort_tokens_awarded += EFFORT_TOKEN_REWARDS["handwriting_bonus"]
            effort_token_reasons.append("handwriting_bonus")
        if leveled_up and level_after == 5:
            effort_tokens_awarded += EFFORT_TOKEN_REWARDS["word_mastered"]
            effort_token_reasons.append("word_mastered")
        elif leveled_up:
            effort_tokens_awarded += EFFORT_TOKEN_REWARDS["level_up"]
            effort_token_reasons.append("level_up")
    if was_challenging:
        effort_tokens_awarded += EFFORT_TOKEN_REWARDS["challenging_word"]
        effort_token_reasons.append("challenging_word")
    if is_bounce_back:
        effort_tokens_awarded += EFFORT_TOKEN_REWARDS["bounce_back_retry"]
        effort_token_reasons.append("bounce_back_retry")
    if is_breakthrough:
        effort_tokens_awarded += EFFORT_TOKEN_REWARDS["breakthrough"]
        effort_token_reasons.append("breakthrough")
    if closer_miss:
        effort_tokens_awarded += EFFORT_TOKEN_REWARDS["closer_than_last_time"]
        effort_token_reasons.append("closer_than_last_time")
    if mnemonic_bonus_eligible:
        effort_tokens_awarded += EFFORT_TOKEN_REWARDS["mnemonic_exploration"]
        effort_token_reasons.append("mnemonic_exploration")

    micro_celebrations: list[dict[str, Any]] = []
    if earned_handwriting_bonus:
        micro_celebrations.append(
            {
                "type": "handwriting_bonus",
                "title": "Writing Bonus!",
                "message": f"+1 extra Treasure Token for writing '{word}' on paper!",
                "tokens": EFFORT_TOKEN_REWARDS["handwriting_bonus"],
            }
        )
    if is_breakthrough:
        micro_celebrations.append(
            {
                "type": "breakthrough",
                "title": "Breakthrough!",
                "message": f"You conquered '{word}' after sticking with it!",
                "tokens": EFFORT_TOKEN_REWARDS["breakthrough"],
            }
        )
    if is_bounce_back:
        micro_celebrations.append(
            {
                "type": "bounce_back",
                "title": "Bounce-Back Star!",
                "message": f"You used the hint and nailed '{word}' on the retry! +1 Brain-Builder Token.",
                "tokens": EFFORT_TOKEN_REWARDS["bounce_back_retry"],
            }
        )
    if closer_miss:
        matched = eval_result.get("matched_letters", 0)
        total_l = eval_result.get("total_letters", len(word))
        micro_celebrations.append(
            {
                "type": "closer_than_last_time",
                "title": "Closer Than Last Time!",
                "message": f"You got {matched} of {total_l} letters right — even closer than before!",
                "tokens": EFFORT_TOKEN_REWARDS["closer_than_last_time"],
            }
        )
    if was_challenging:
        micro_celebrations.append(
            {
                "type": "effort_token",
                "title": "Brain-Builder Effort!",
                "message": f"+1 Effort Token for tackling a challenging word ('{word}')!",
                "tokens": EFFORT_TOKEN_REWARDS["challenging_word"],
            }
        )
    if mnemonic_bonus_eligible:
        micro_celebrations.append(
            {
                "type": "mnemonic_exploration",
                "title": "Memory-Trick Explorer!",
                "message": f"+1 Effort Token for using a memory trick on '{word}'!",
                "tokens": EFFORT_TOKEN_REWARDS["mnemonic_exploration"],
            }
        )
    if maintenance_refresh:
        micro_celebrations.append(
            {
                "type": "maintenance_refresh",
                "title": "Gold Star Refresh!",
                "message": f"'{word}' is still rock-solid at Mastered!",
                "tokens": 0,
            }
        )

    tier_after = get_tier_info(level_after, tiers)
    level_up_celebration: dict[str, Any] | None = None
    if leveled_up:
        is_mastered = level_after == 5
        level_up_celebration = {
            "level_before": level_before,
            "level_after": level_after,
            "level_label": tier_after["label"],
            "celebration_tier": tier_after["celebration_tier"],
            "is_mastered": is_mastered,
            "title": "Word Mastered!" if is_mastered else "Level Up!",
            "message": (
                f"Amazing! '{word}' reached {tier_after['label']}!"
                if is_mastered
                else f"Level Up! '{word}' climbed from Level {level_before} to Level {level_after} ({tier_after['label']})!"
            ),
        }

    is_rule_exception = bool((word_meta or {}).get("is_rule_exception", False))
    recent_misses = sum(1 for a in all_attempts_asc[-3:] if not a["is_correct"])
    show_mnemonic_workshop = bool(
        needs_reteach
        or (not is_correct and (is_rule_exception or recent_misses >= 2))
    )

    final_stats = compute_timeline_stats(
        all_attempts_asc,
        now=current_ts,
        mastery_level=level_after,
        level_changed_at=level_changed_at,
        tiers=tiers,
    )
    progress_to_next = compute_progress_to_next_level(
        mastery_level=level_after,
        current_streak=current_streak,
        timeline_stats=final_stats,
        recent_attempts_asc=all_attempts_asc,
        tiers=tiers,
    )

    updated_progress = {
        "grade_level": grade_level,
        "word_id": word_id,
        "word": word,
        "mastery_level": level_after,
        "correct_count": correct_count,
        "incorrect_count": incorrect_count,
        "current_streak": current_streak,
        "best_streak": best_streak,
        "effort_tokens_earned": prev_effort_tokens + effort_tokens_awarded,
        "needs_reteach": needs_reteach,
        "custom_mnemonic_text": custom_mnemonic_text,
        "introduced_at": introduced_at,
        "last_attempted_at": current_ts,
        "last_correct_at": last_correct_at,
        "last_incorrect_at": last_incorrect_at,
        "next_review_at": next_review_at,
        "level_changed_at": level_changed_at,
    }

    return {
        "level_before": level_before,
        "level_after": level_after,
        "level_label": tier_after["label"],
        "leveled_up": leveled_up,
        "stepped_back": stepped_back,
        "needs_reteach": needs_reteach,
        "review_soon": review_soon,
        "is_breakthrough": is_breakthrough,
        "is_bounce_back": is_bounce_back,
        "show_mnemonic_workshop": show_mnemonic_workshop,
        "next_review_at": next_review_at,
        "effort_tokens_awarded": effort_tokens_awarded,
        "effort_token_reasons": effort_token_reasons,
        "level_up_celebration": level_up_celebration,
        "micro_celebrations": micro_celebrations,
        "progress_to_next_level": progress_to_next,
        "timeline_stats": final_stats,
        "updated_progress": updated_progress,
    }


def classify_word_bucket(
    progress: dict[str, Any] | None,
    timeline_stats: dict[str, Any],
    now: float | None = None,
) -> str:
    """Classify a word into 'new', 'challenging', 'developing', or 'confident'."""
    _ = now  # kept for signature consistency
    total_attempts = int(timeline_stats.get("total_attempts", 0))
    if progress is None or (int(progress.get("mastery_level", 0)) == 0 and total_attempts == 0):
        return "new"

    mastery_level = int(progress.get("mastery_level", 0))
    needs_reteach = bool(progress.get("needs_reteach", False))
    correct_count = int(progress.get("correct_count", timeline_stats.get("correct_count", 0)))
    incorrect_count = int(progress.get("incorrect_count", timeline_stats.get("incorrect_count", 0)))
    last_5_acc = float(timeline_stats.get("last_5_accuracy", 0.0))
    trend = str(timeline_stats.get("trend", "steady"))

    if (
        needs_reteach
        or (total_attempts > 0 and last_5_acc < 0.6)
        or (incorrect_count >= 1 and incorrect_count >= correct_count)
        or (trend == "slipping" and last_5_acc < 0.8)
    ):
        return "challenging"

    if mastery_level >= 4 and last_5_acc >= 0.75:
        return "confident"

    return "developing"


def build_warmup_queue(
    all_words: list[dict[str, Any]],
    progress_map: dict[str, dict[str, Any]],
    attempts_map: dict[str, list[dict[str, Any]]],
    config: dict[str, Any] | None = None,
    now: float | None = None,
    *,
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select a balanced 3-bucket warmup set with cold-start backfill and confidence-sandwich ordering."""
    current_ts = time.time() if now is None else float(now)
    cfg = dict(DEFAULT_WARMUP_CONFIG)
    if config:
        cfg.update(config)
    mix = dict(DEFAULT_WARMUP_CONFIG["mix"])
    if config and isinstance(config.get("mix"), dict):
        mix.update(config["mix"])

    total_target = max(1, int(cfg.get("total_words", 12)))
    quota_confident = max(0, int(mix.get("confident", 4)))
    quota_challenging = max(0, int(mix.get("challenging", 4)))
    quota_developing = max(0, int(mix.get("developing", 4)))

    candidates: dict[str, list[dict[str, Any]]] = {
        "challenging": [],
        "developing": [],
        "confident": [],
        "new": [],
    }

    for idx, word_meta in enumerate(all_words):
        wid = str(word_meta["word_id"])
        prog = progress_map.get(wid)
        att = attempts_map.get(wid, [])
        level = int(prog["mastery_level"]) if prog else 0
        level_changed_at = prog.get("level_changed_at") if prog else None
        stats = compute_timeline_stats(
            att,
            now=current_ts,
            mastery_level=level,
            level_changed_at=level_changed_at,
            tiers=tiers,
        )
        bucket = classify_word_bucket(prog, stats, now=current_ts)
        next_review = float(prog["next_review_at"]) if (prog and prog.get("next_review_at") is not None) else 0.0
        last_attempted = float(prog["last_attempted_at"]) if (prog and prog.get("last_attempted_at") is not None) else 0.0
        streak = int(prog["current_streak"]) if prog else 0
        needs_reteach = bool(prog.get("needs_reteach", False)) if prog else False

        candidates[bucket].append(
            {
                "word_id": wid,
                "word": str(word_meta["word"]),
                "bucket": bucket,
                "mastery_level": level,
                "tier_label": get_tier_info(level, tiers)["label"],
                "needs_teach": level == 0 or needs_reteach,
                "is_due": next_review <= current_ts,
                "overdue_seconds": max(0.0, current_ts - next_review) if next_review > 0 else 0.0,
                "last_attempted_at": last_attempted,
                "current_streak": streak,
                "recency_score": stats["recency_score"],
                "last_5_attempts": stats["last_5_attempts"],
                "source_index": idx,
                "word_meta": word_meta,
                "progress": prog,
                "timeline_stats": stats,
            }
        )

    # Sort each bucket by spec priority
    candidates["challenging"].sort(
        key=lambda c: (
            0 if c["needs_teach"] else 1,
            -c["overdue_seconds"],
            c["recency_score"],
            c["source_index"],
        )
    )
    candidates["developing"].sort(
        key=lambda c: (
            0 if c["is_due"] else 1,
            c["last_5_attempts"],
            c["last_attempted_at"],
            c["source_index"],
        )
    )
    candidates["confident"].sort(
        key=lambda c: (
            c["last_attempted_at"],
            -c["mastery_level"],
            c["source_index"],
        )
    )
    candidates["new"].sort(key=lambda c: c["source_index"])

    chosen_ids: set[str] = set()
    confident_picks: list[dict[str, Any]] = []
    challenging_picks: list[dict[str, Any]] = []
    developing_picks: list[dict[str, Any]] = []

    def _take(pool: list[dict[str, Any]], count: int, slot_bucket: str) -> list[dict[str, Any]]:
        taken: list[dict[str, Any]] = []
        for item in pool:
            if len(taken) >= count:
                break
            if item["word_id"] in chosen_ids:
                continue
            chosen_ids.add(item["word_id"])
            entry = dict(item)
            entry["slot_bucket"] = slot_bucket
            taken.append(entry)
        return taken

    # 1. Confident slots (backfill from Developing with highest streak first)
    confident_picks.extend(_take(candidates["confident"], quota_confident, "confident"))
    if len(confident_picks) < quota_confident:
        dev_by_high_streak = sorted(
            candidates["developing"],
            key=lambda c: (-c["current_streak"], -c["mastery_level"], c["source_index"]),
        )
        confident_picks.extend(
            _take(dev_by_high_streak, quota_confident - len(confident_picks), "confident")
        )

    # 2. Challenging slots (backfill from Developing lowest streak first, then 1+ New)
    challenging_picks.extend(_take(candidates["challenging"], quota_challenging, "challenging"))
    if len(challenging_picks) < quota_challenging:
        dev_by_low_streak = sorted(
            candidates["developing"],
            key=lambda c: (c["current_streak"], c["recency_score"], c["source_index"]),
        )
        challenging_picks.extend(
            _take(dev_by_low_streak, quota_challenging - len(challenging_picks), "challenging")
        )
    if len(challenging_picks) < quota_challenging:
        challenging_picks.extend(
            _take(candidates["new"], quota_challenging - len(challenging_picks), "challenging")
        )

    # 3. Developing slots
    developing_picks.extend(_take(candidates["developing"], quota_developing, "developing"))

    # 4. General cold-start backfill if total < total_target
    remaining_needed = total_target - (len(confident_picks) + len(challenging_picks) + len(developing_picks))
    if remaining_needed > 0:
        for fallback_pool_name in ("new", "developing", "challenging", "confident"):
            if remaining_needed <= 0:
                break
            extra = _take(candidates[fallback_pool_name], remaining_needed, fallback_pool_name)
            if fallback_pool_name == "confident":
                confident_picks.extend(extra)
            elif fallback_pool_name == "challenging":
                challenging_picks.extend(extra)
            else:
                developing_picks.extend(extra)
            remaining_needed -= len(extra)

    # Cap to total_target while keeping buckets balanced
    all_selected = confident_picks + challenging_picks + developing_picks
    if len(all_selected) > total_target:
        # Trim evenly from the end
        overflow = len(all_selected) - total_target
        for pool in (developing_picks, challenging_picks, confident_picks):
            while overflow > 0 and pool:
                pool.pop()
                overflow -= 1

    # 5. Confidence-Sandwich ordering:
    # Start with 1 confident (quick win), interleave challenging & developing in middle, end with confident.
    ordered: list[dict[str, Any]] = []
    opener: dict[str, Any] | None = confident_picks.pop(0) if confident_picks else None
    closer: dict[str, Any] | None = confident_picks.pop(-1) if confident_picks else None

    # Interleave remaining middle items (challenging, developing, any extra confident)
    middle: list[dict[str, Any]] = []
    left = list(challenging_picks)
    right = list(developing_picks) + list(confident_picks)
    while left or right:
        if left:
            middle.append(left.pop(0))
        if right:
            middle.append(right.pop(0))

    if opener is not None:
        ordered.append(opener)
    ordered.extend(middle)
    if closer is not None:
        ordered.append(closer)

    input_policy_cfg = cfg.get("input_policy") if isinstance(cfg.get("input_policy"), dict) else None
    bucket_counts = {"challenging": 0, "developing": 0, "confident": 0, "new": 0}
    max_non_paper_in_session = max(1, int(round(len(ordered) * 0.35))) if ordered else 0
    non_paper_assigned = 0
    items: list[dict[str, Any]] = []
    for pos, item in enumerate(ordered, start=1):
        b = item["bucket"]
        bucket_counts[b] = bucket_counts.get(b, 0) + 1
        force_paper = non_paper_assigned >= max_non_paper_in_session
        policy = determine_input_policy(
            item["mastery_level"],
            attempts_map.get(item["word_id"], []),
            config=input_policy_cfg,
            force_paper=force_paper,
        )
        if policy["recommended_mode"] == "voice_spelling":
            non_paper_assigned += 1
        items.append(
            {
                "position": pos,
                "word_id": item["word_id"],
                "word": item["word"],
                "bucket": b,
                "slot_bucket": item["slot_bucket"],
                "needs_teach": item["needs_teach"],
                "mastery_level": item["mastery_level"],
                "tier_label": item["tier_label"],
                "input_policy": policy,
                "word_meta": item["word_meta"],
                "progress": item["progress"],
                "timeline_stats": item["timeline_stats"],
            }
        )

    return {
        "total_words": len(items),
        "default_input_mode": str(cfg.get("default_input_mode", "typing")),
        "bucket_counts": bucket_counts,
        "items": items,
    }


def build_teaching_card(
    word_meta: dict[str, Any],
    progress: dict[str, Any] | None = None,
    *,
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble the teaching & mnemonic workshop payload for a spelling word."""
    word = str(word_meta["word"]).strip()
    mnemonic = word_meta.get("mnemonic")
    custom_mnemonic = (progress or {}).get("custom_mnemonic_text")
    level = int((progress or {}).get("mastery_level", 0))
    tier = get_tier_info(level, tiers)

    return {
        "word_id": word_meta["word_id"],
        "word": word,
        "grade_level": int(word_meta.get("grade_level", 1)),
        "skill_id": word_meta.get("skill_id", "ela.spelling.grade1_core"),
        "source": word_meta.get("source", "curriculum"),
        "phonics_group": word_meta.get("phonics_group"),
        "phonics_chunks": list(word_meta.get("phonics_chunks") or [word]),
        "is_rule_exception": bool(word_meta.get("is_rule_exception", False)),
        "teaching_tip": word_meta.get("teaching_tip") or f"Sound out each chunk of '{word}'.",
        "mnemonic": mnemonic,
        "custom_mnemonic_text": custom_mnemonic,
        "active_mnemonic_text": custom_mnemonic or (mnemonic.get("trick_text") if isinstance(mnemonic, dict) else None),
        "example_sentence": word_meta.get("example_sentence") or f"Let's practice the word {word}.",
        "read_aloud_text": word_meta.get("read_aloud_text") or f"Spell the word {word}. {word}.",
        "watch_reversals": list(word_meta.get("watch_reversals") or []),
        "remediation_id": word_meta.get("remediation_id"),
        "paper_layout_hint": word_meta.get("paper_layout_hint") or f"Write '{word}' neatly on the line.",
        "mastery_level": level,
        "tier_label": tier["label"],
        "needs_reteach": bool((progress or {}).get("needs_reteach", False)),
        "show_mnemonic_proactively": bool(
            word_meta.get("is_rule_exception")
            or mnemonic
            or custom_mnemonic
            or (progress or {}).get("needs_reteach")
        ),
    }


def determine_input_policy(
    mastery_level: int,
    attempts: list[dict[str, Any]] | None,
    *,
    config: dict[str, Any] | None = None,
    force_paper: bool = False,
) -> dict[str, Any]:
    """Determine unified handwriting-first input mode policy (20-40% typing+voice cap on L0-3; L4-5 strictly handwriting-only)."""
    cfg = dict(DEFAULT_INPUT_POLICY_CONFIG)
    if config:
        cfg.update(config)

    hw_min_level = int(cfg.get("handwriting_only_min_level", 4))
    max_typing_ratio = float(cfg.get("max_typing_ratio", 0.40))

    ordered = _sort_attempts_asc(attempts)
    paper_attempts = sum(1 for a in ordered if str(a.get("response_mode", "")) == "paper_photo")
    typing_attempts = sum(1 for a in ordered if str(a.get("response_mode", "")) == "typing")
    voice_attempts = sum(1 for a in ordered if str(a.get("response_mode", "")) == "voice_spelling")
    non_paper_attempts = typing_attempts + voice_attempts
    total = paper_attempts + non_paper_attempts
    typing_ratio = round(non_paper_attempts / total, 4) if total > 0 else 0.0
    last_mode = str(ordered[-1].get("response_mode", "")) if ordered else None

    if int(mastery_level) >= hw_min_level:
        return {
            "handwriting_only": True,
            "typing_allowed": False,
            "voice_allowed": False,
            "recommended_mode": "paper_photo",
            "allowed_modes": ["paper_photo"],
            "reason": "level_4_5_handwriting_only",
            "paper_attempts": paper_attempts,
            "typing_attempts": typing_attempts,
            "voice_attempts": voice_attempts,
            "non_paper_attempts": non_paper_attempts,
            "typing_ratio": typing_ratio,
        }

    seeded_eligible = (int(mastery_level) >= 1) and (total == 0)
    can_non_paper = (not force_paper) and (
        seeded_eligible
        or (
            (paper_attempts >= 1)
            and (last_mode == "paper_photo")
            and (((non_paper_attempts + 1) / (total + 1)) <= max_typing_ratio + 1e-9)
        )
    )
    if can_non_paper:
        return {
            "handwriting_only": False,
            "typing_allowed": False,
            "voice_allowed": True,
            "recommended_mode": "voice_spelling",
            "allowed_modes": ["paper_photo", "voice_spelling"],
            "reason": "voice_turn_allowed",
            "paper_attempts": paper_attempts,
            "typing_attempts": typing_attempts,
            "voice_attempts": voice_attempts,
            "non_paper_attempts": non_paper_attempts,
            "typing_ratio": typing_ratio,
        }

    return {
        "handwriting_only": False,
        "typing_allowed": False,
        "voice_allowed": False,
        "recommended_mode": "paper_photo",
        "allowed_modes": ["paper_photo"],
        "reason": "handwriting_practice_turn",
        "paper_attempts": paper_attempts,
        "typing_attempts": typing_attempts,
        "voice_attempts": voice_attempts,
        "non_paper_attempts": non_paper_attempts,
        "typing_ratio": typing_ratio,
    }


def sort_words_simplest_first(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order words by teacher's weekly sequence (school_week ASC, week_order ASC) first, then difficulty/length/order."""
    indexed = list(enumerate(words))

    def _sort_key(pair: tuple[int, dict[str, Any]]) -> tuple[int, int, int, int, int, int]:
        idx, w = pair
        sw = w.get("school_week")
        wo = w.get("week_order")
        if sw is not None:
            return (
                0,
                int(sw),
                int(wo) if wo is not None else 9999,
                DIFFICULTY_ORDER.get(str(w.get("difficulty", "standard")).lower(), 1),
                len(str(w.get("word", "")).strip()),
                idx,
            )
        return (
            1,
            9999,
            9999,
            DIFFICULTY_ORDER.get(str(w.get("difficulty", "standard")).lower(), 1),
            len(str(w.get("word", "")).strip()),
            idx,
        )

    indexed.sort(key=_sort_key)
    return [w for _, w in indexed]


def select_next_lesson_words(
    all_words: list[dict[str, Any]],
    progress_map: dict[str, dict[str, Any]],
    *,
    lesson_size: int = 10,
) -> list[dict[str, Any]]:
    """Select up to `lesson_size` unstarted (Level 0) words ordered simplest-first."""
    limit = max(1, int(lesson_size))
    unstarted = [
        w
        for w in all_words
        if int((progress_map.get(str(w["word_id"])) or {}).get("mastery_level", 0)) == 0
    ]
    ordered = sort_words_simplest_first(unstarted)
    return ordered[:limit]


def compute_repractice_score(
    progress: dict[str, Any] | None,
    timeline_stats: dict[str, Any],
    now: float | None = None,
    *,
    tiers: dict[int, dict[str, Any]] | None = None,
    cooldown_override_seconds: float | None = None,
    recent_attempts_asc: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute a 0..100 Re-Practice Priority Score with a hard tier-aware cooldown block."""
    current_ts = time.time() if now is None else float(now)
    empty_components = {
        "overdue": 0.0,
        "tier_weight": 0.0,
        "struggle": 0.0,
        "near_level_up": 0.0,
    }
    if progress is None or int(progress.get("mastery_level", 0)) == 0:
        return {
            "eligible": False,
            "blocked_by_cooldown": False,
            "repractice_score": 0.0,
            "reason": "not_started",
            "cooldown_until": None,
            "cooldown_remaining_seconds": 0.0,
            "score_components": empty_components,
        }

    level = max(1, min(5, int(progress.get("mastery_level", 1))))
    tier = get_tier_info(level, tiers)
    last_attempted = progress.get("last_attempted_at")

    if cooldown_override_seconds is not None:
        cooldown_sec = max(0.0, float(cooldown_override_seconds))
    else:
        cooldown_sec = max(0.0, float(tier.get("cooldown_hours", 0.0)) * 3600.0)

    cooldown_until: float | None = None
    if last_attempted is not None and cooldown_sec > 0.0:
        cooldown_until = float(last_attempted) + cooldown_sec
        if current_ts < cooldown_until:
            return {
                "eligible": False,
                "blocked_by_cooldown": True,
                "repractice_score": 0.0,
                "reason": "cooldown",
                "cooldown_until": cooldown_until,
                "cooldown_remaining_seconds": round(max(0.0, cooldown_until - current_ts), 2),
                "score_components": empty_components,
            }

    # 1. Overdue component (0..40): reaches 25 at 1.0x target_interval, up to 40 when very overdue
    target_interval_days = max(0.1, float(tier.get("review_interval_days", 1.0)))
    target_interval_sec = target_interval_days * SECONDS_PER_DAY
    if last_attempted is not None:
        elapsed_sec = max(0.0, current_ts - float(last_attempted))
    else:
        elapsed_sec = target_interval_sec
    ratio = elapsed_sec / target_interval_sec
    if ratio <= 1.0:
        overdue_pts = 25.0 * ratio
    else:
        overdue_pts = min(40.0, 25.0 + 15.0 * min(1.0, (ratio - 1.0) / 2.0))

    # 2. Tier importance weight (0..25)
    default_tier_weights = {1: 25.0, 2: 22.0, 3: 16.0, 4: 10.0, 5: 6.0}
    tier_weight_pts = float(tier.get("tier_weight", default_tier_weights.get(level, 10.0)))
    tier_weight_pts = max(0.0, min(25.0, tier_weight_pts))

    # 3. Struggle component (0..25): +15 needs_reteach, +8 slipping, +(1 - recency_score) * 12 (capped at 25)
    needs_reteach = bool(progress.get("needs_reteach", False))
    trend = str(timeline_stats.get("trend", "steady"))
    recency_score = max(0.0, min(1.0, float(timeline_stats.get("recency_score", 0.0))))
    raw_struggle = (
        (15.0 if needs_reteach else 0.0)
        + (8.0 if trend == "slipping" else 0.0)
        + ((1.0 - recency_score) * 12.0)
    )
    struggle_pts = max(0.0, min(25.0, raw_struggle))

    # 4. Near level-up component (0..10): +10 if within 1 hit/day of next level
    near_level_up_pts = 0.0
    rule = tier.get("promote_rule")
    if rule and level < 5:
        current_streak = int(progress.get("current_streak", 0))
        min_streak = int(rule["min_streak"])
        min_recent_correct = int(rule["min_recent_correct"])
        recent_window = int(rule["recent_window"])
        min_days = int(rule.get("min_distinct_days", 0))
        use_since_level = bool(rule.get("distinct_days_since_level_change", False))

        if recent_attempts_asc is not None:
            recent_hits = sum(1 for a in recent_attempts_asc[-recent_window:] if a.get("is_correct"))
        else:
            recent_hits = min(min_recent_correct, int(timeline_stats.get("last_5_correct", 0)))

        days_current = int(
            timeline_stats.get("distinct_correct_days_since_level_change", 0)
            if use_since_level
            else timeline_stats.get("distinct_correct_days", 0)
        )
        hits_needed = max(0, min_recent_correct - recent_hits)
        streak_needed = max(0, min_streak - current_streak)
        days_needed = max(0, min_days - days_current)

        if max(hits_needed, streak_needed) <= 1 and days_needed <= 1 and (hits_needed + streak_needed + days_needed) >= 1:
            near_level_up_pts = 10.0

    total_score = round(min(100.0, overdue_pts + tier_weight_pts + struggle_pts + near_level_up_pts), 2)
    return {
        "eligible": True,
        "blocked_by_cooldown": False,
        "repractice_score": total_score,
        "reason": "ready",
        "cooldown_until": cooldown_until,
        "cooldown_remaining_seconds": 0.0,
        "score_components": {
            "overdue": round(overdue_pts, 2),
            "tier_weight": round(tier_weight_pts, 2),
            "struggle": round(struggle_pts, 2),
            "near_level_up": round(near_level_up_pts, 2),
        },
    }


def build_practice_queue(
    all_words: list[dict[str, Any]],
    progress_map: dict[str, dict[str, Any]],
    attempts_map: dict[str, list[dict[str, Any]]],
    config: dict[str, Any] | None = None,
    now: float | None = None,
    *,
    ignore_cooldown: bool = False,
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a Practice queue ranked by Re-Practice Priority Score with hard cooldown gating and cold-start fallback."""
    current_ts = time.time() if now is None else float(now)
    cfg = dict(DEFAULT_WARMUP_CONFIG)
    if config:
        cfg.update(config)
    total_target = max(1, int(cfg.get("total_words", 12)))
    default_input_mode = str(cfg.get("default_input_mode", "typing"))
    cooldown_override = cfg.get("cooldown_override_seconds")
    input_policy_cfg = cfg.get("input_policy") if isinstance(cfg.get("input_policy"), dict) else None

    practiced_entries: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for idx, word_meta in enumerate(all_words):
        wid = str(word_meta["word_id"])
        prog = progress_map.get(wid)
        if prog is not None and int(prog.get("mastery_level", 0)) >= 1:
            practiced_entries.append((idx, word_meta, prog))

    # Cold-start fallback: 0 words practiced yet -> pick simplest Level 0 words first
    if not practiced_entries:
        simplest = sort_words_simplest_first(all_words)[:total_target]
        items: list[dict[str, Any]] = []
        for pos, word_meta in enumerate(simplest, start=1):
            wid = str(word_meta["word_id"])
            prog = progress_map.get(wid)
            att = attempts_map.get(wid, [])
            stats = compute_timeline_stats(att, now=current_ts, mastery_level=0, tiers=tiers)
            policy = determine_input_policy(0, att, config=input_policy_cfg)
            items.append(
                {
                    "position": pos,
                    "word_id": wid,
                    "word": str(word_meta["word"]),
                    "bucket": "new",
                    "slot_bucket": "new",
                    "needs_teach": True,
                    "mastery_level": 0,
                    "tier_label": get_tier_info(0, tiers)["label"],
                    "repractice_score": 0.0,
                    "score_components": {
                        "overdue": 0.0,
                        "tier_weight": 0.0,
                        "struggle": 0.0,
                        "near_level_up": 0.0,
                    },
                    "eligible": True,
                    "blocked_by_cooldown": False,
                    "cooldown_until": None,
                    "input_policy": policy,
                    "word_meta": word_meta,
                    "progress": prog,
                    "timeline_stats": stats,
                }
            )
        return {
            "total_words": len(items),
            "default_input_mode": default_input_mode,
            "cold_start_simplest": True,
            "all_in_cooldown": False,
            "next_available_at": None,
            "cooldown_remaining_seconds": 0.0,
            "ready_count": len(items),
            "cooldown_count": 0,
            "bucket_counts": {"challenging": 0, "developing": 0, "confident": 0, "new": len(items)},
            "items": items,
        }

    eligible_candidates: list[dict[str, Any]] = []
    cooldown_untils: list[float] = []
    cooldown_count = 0

    for idx, word_meta, prog in practiced_entries:
        wid = str(word_meta["word_id"])
        att = attempts_map.get(wid, [])
        att_asc = _sort_attempts_asc(att)
        level = int(prog.get("mastery_level", 1))
        stats = compute_timeline_stats(
            att_asc,
            now=current_ts,
            mastery_level=level,
            level_changed_at=prog.get("level_changed_at"),
            tiers=tiers,
        )
        effective_cooldown = 0.0 if ignore_cooldown else cooldown_override
        score_info = compute_repractice_score(
            prog,
            stats,
            now=current_ts,
            tiers=tiers,
            cooldown_override_seconds=effective_cooldown,
            recent_attempts_asc=att_asc,
        )
        if score_info["blocked_by_cooldown"]:
            cooldown_count += 1
            if score_info["cooldown_until"] is not None:
                cooldown_untils.append(float(score_info["cooldown_until"]))
            continue

        if score_info["eligible"]:
            bucket = classify_word_bucket(prog, stats, now=current_ts)
            eligible_candidates.append(
                {
                    "word_id": wid,
                    "word": str(word_meta["word"]),
                    "bucket": bucket,
                    "slot_bucket": bucket,
                    "needs_teach": bool(prog.get("needs_reteach", False)),
                    "mastery_level": level,
                    "tier_label": get_tier_info(level, tiers)["label"],
                    "repractice_score": score_info["repractice_score"],
                    "score_components": score_info["score_components"],
                    "eligible": True,
                    "blocked_by_cooldown": False,
                    "cooldown_until": score_info["cooldown_until"],
                    "last_attempted_at": float(prog.get("last_attempted_at") or 0.0),
                    "source_index": idx,
                    "word_meta": word_meta,
                    "progress": prog,
                    "timeline_stats": stats,
                }
            )

    if not eligible_candidates:
        earliest = min(cooldown_untils) if cooldown_untils else None
        remaining = round(max(0.0, earliest - current_ts), 2) if earliest is not None else 0.0
        return {
            "total_words": 0,
            "default_input_mode": default_input_mode,
            "cold_start_simplest": False,
            "all_in_cooldown": True,
            "next_available_at": earliest,
            "cooldown_remaining_seconds": remaining,
            "ready_count": 0,
            "cooldown_count": cooldown_count,
            "bucket_counts": {"challenging": 0, "developing": 0, "confident": 0, "new": 0},
            "items": [],
        }

    # Rank strictly by highest repractice_score first (oldest attempt as deterministic tiebreaker)
    eligible_candidates.sort(
        key=lambda c: (-c["repractice_score"], c["last_attempted_at"], c["source_index"])
    )
    selected = eligible_candidates[:total_target]

    bucket_counts = {"challenging": 0, "developing": 0, "confident": 0, "new": 0}
    max_non_paper_in_session = max(1, int(round(len(selected) * 0.35))) if selected else 0
    non_paper_assigned = 0
    items = []
    for pos, item in enumerate(selected, start=1):
        b = item["bucket"]
        bucket_counts[b] = bucket_counts.get(b, 0) + 1
        att = attempts_map.get(item["word_id"], [])
        force_paper = non_paper_assigned >= max_non_paper_in_session
        policy = determine_input_policy(
            item["mastery_level"],
            att,
            config=input_policy_cfg,
            force_paper=force_paper,
        )
        if policy["recommended_mode"] == "voice_spelling":
            non_paper_assigned += 1
        items.append(
            {
                "position": pos,
                "word_id": item["word_id"],
                "word": item["word"],
                "bucket": b,
                "slot_bucket": item["slot_bucket"],
                "needs_teach": item["needs_teach"],
                "mastery_level": item["mastery_level"],
                "tier_label": item["tier_label"],
                "repractice_score": item["repractice_score"],
                "score_components": item["score_components"],
                "eligible": True,
                "blocked_by_cooldown": False,
                "cooldown_until": item["cooldown_until"],
                "input_policy": policy,
                "word_meta": item["word_meta"],
                "progress": item["progress"],
                "timeline_stats": item["timeline_stats"],
            }
        )

    # Start Practice on Word #1 with a voice_spelling word whenever one is in the set
    first_voice_idx = next(
        (i for i, it in enumerate(items) if it["input_policy"]["recommended_mode"] == "voice_spelling"),
        None,
    )
    if first_voice_idx is not None and first_voice_idx > 0:
        items.insert(0, items.pop(first_voice_idx))
        for new_pos, it in enumerate(items, start=1):
            it["position"] = new_pos

    return {
        "total_words": len(items),
        "default_input_mode": default_input_mode,
        "cold_start_simplest": False,
        "all_in_cooldown": False,
        "next_available_at": None,
        "cooldown_remaining_seconds": 0.0,
        "ready_count": len(eligible_candidates),
        "cooldown_count": cooldown_count,
        "bucket_counts": bucket_counts,
        "items": items,
    }


def list_curriculum_units(
    all_words: list[dict[str, Any]],
    progress_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group curriculum words by unit_name in teacher school_week order with per-level progress counts."""
    grouped: dict[str, dict[str, Any]] = {}
    for idx, w in enumerate(all_words):
        u_name = str(w.get("unit_name") or "Other Words").strip() or "Other Words"
        sw = w.get("school_week")
        sw_int = int(sw) if sw is not None else None
        if u_name not in grouped:
            grouped[u_name] = {
                "unit_name": u_name,
                "school_week": sw_int,
                "first_idx": idx,
                "words": [],
            }
        else:
            if sw_int is not None and (
                grouped[u_name]["school_week"] is None or sw_int < grouped[u_name]["school_week"]
            ):
                grouped[u_name]["school_week"] = sw_int
        grouped[u_name]["words"].append((idx, w))

    ordered_groups = sorted(
        grouped.values(),
        key=lambda g: (
            0 if g["school_week"] is not None else 1,
            g["school_week"] if g["school_week"] is not None else 9999,
            g["first_idx"],
        ),
    )

    units: list[dict[str, Any]] = []
    for g in ordered_groups:
        unit_words = [
            w
            for _, w in sorted(
                g["words"],
                key=lambda pair: (
                    int(pair[1]["week_order"]) if pair[1].get("week_order") is not None else 9999,
                    pair[0],
                ),
            )
        ]
        level_counts: dict[int, int] = {lvl: 0 for lvl in range(6)}
        practiced_count = 0
        mastered_count = 0
        for w in unit_words:
            prog = progress_map.get(str(w["word_id"]))
            lvl = max(0, min(5, int(prog.get("mastery_level", 0)))) if prog else 0
            level_counts[lvl] += 1
            if lvl >= 1:
                practiced_count += 1
            if lvl == 5:
                mastered_count += 1

        unit_key = re.sub(r"[^a-z0-9]+", "-", g["unit_name"].lower()).strip("-") or "unit"
        guide = UNIT_EDUCATIONAL_GUIDE.get(g["unit_name"]) or {
            "rule_summary": "Targeted Grade 1 spelling & phonics practice",
            "background": (
                f"Focused spelling practice for {g['unit_name']}, building automatic letter-sound mapping "
                "through see, spell aloud, and handwritten recall."
            ),
            "parent_steps": [
                "Say the word slowly together and break it into clear sound chunks.",
                "Have your child spell it out loud while looking, then write it from memory.",
            ],
            "watch_out_for": "Rushing through middle vowel sounds or reversing b/d and p/q.",
        }
        units.append(
            {
                "unit_key": unit_key,
                "school_week": g["school_week"],
                "unit_name": g["unit_name"],
                "rule_summary": guide["rule_summary"],
                "background": guide["background"],
                "parent_steps": list(guide.get("parent_steps") or []),
                "watch_out_for": str(guide.get("watch_out_for") or ""),
                "total_words": len(unit_words),
                "practiced_count": practiced_count,
                "mastered_count": mastered_count,
                "level_counts": level_counts,
                "sample_words": [str(w["word"]) for w in unit_words[:5]],
                "word_ids": [str(w["word_id"]) for w in unit_words],
            }
        )
    return units


def build_target_practice_queue(
    all_words: list[dict[str, Any]],
    progress_map: dict[str, dict[str, Any]],
    attempts_map: dict[str, list[dict[str, Any]]],
    *,
    unit_name: str | None = None,
    school_week: int | None = None,
    word_ids: list[str] | None = None,
    config: dict[str, Any] | None = None,
    now: float | None = None,
    tiers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a targeted practice queue for a chosen school unit/week/word list, ignoring cooldowns."""
    current_ts = time.time() if now is None else float(now)
    cfg = dict(DEFAULT_WARMUP_CONFIG)
    if config:
        cfg.update(config)
    default_input_mode = str(cfg.get("default_input_mode", "paper_photo"))
    input_policy_cfg = cfg.get("input_policy") if isinstance(cfg.get("input_policy"), dict) else None

    if word_ids:
        wanted = {str(wid) for wid in word_ids if wid}
        filtered = [w for w in all_words if str(w["word_id"]) in wanted]
    elif unit_name is not None:
        target_u = unit_name.strip().lower()
        filtered = [
            w for w in all_words if str(w.get("unit_name") or "").strip().lower() == target_u
        ]
    elif school_week is not None:
        target_sw = int(school_week)
        filtered = [
            w for w in all_words
            if w.get("school_week") is not None and int(w["school_week"]) == target_sw
        ]
    else:
        filtered = list(all_words)

    ordered_words = sort_words_simplest_first(filtered)

    resolved_unit_name = unit_name
    resolved_school_week = school_week
    if ordered_words:
        if resolved_unit_name is None:
            resolved_unit_name = ordered_words[0].get("unit_name")
        if resolved_school_week is None:
            resolved_school_week = ordered_words[0].get("school_week")

    max_non_paper_in_session = max(1, int(round(len(ordered_words) * 0.35))) if ordered_words else 0
    non_paper_assigned = 0
    bucket_counts = {"challenging": 0, "developing": 0, "confident": 0, "new": 0}
    items: list[dict[str, Any]] = []

    for pos, word_meta in enumerate(ordered_words, start=1):
        wid = str(word_meta["word_id"])
        prog = progress_map.get(wid)
        att = attempts_map.get(wid, [])
        att_asc = _sort_attempts_asc(att)
        level = int(prog.get("mastery_level", 0)) if prog else 0
        stats = compute_timeline_stats(
            att_asc,
            now=current_ts,
            mastery_level=level,
            level_changed_at=prog.get("level_changed_at") if prog else None,
            tiers=tiers,
        )
        score_info = compute_repractice_score(
            prog,
            stats,
            now=current_ts,
            tiers=tiers,
            cooldown_override_seconds=0.0,
            recent_attempts_asc=att_asc,
        )
        bucket = classify_word_bucket(prog, stats, now=current_ts)
        bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1

        force_paper = non_paper_assigned >= max_non_paper_in_session
        policy = determine_input_policy(
            level,
            att_asc,
            config=input_policy_cfg,
            force_paper=force_paper,
        )
        if policy["recommended_mode"] == "voice_spelling":
            non_paper_assigned += 1

        items.append(
            {
                "position": pos,
                "word_id": wid,
                "word": str(word_meta["word"]),
                "bucket": bucket,
                "slot_bucket": bucket,
                "needs_teach": level == 0 or bool((prog or {}).get("needs_reteach", False)),
                "mastery_level": level,
                "tier_label": get_tier_info(level, tiers)["label"],
                "repractice_score": score_info["repractice_score"],
                "score_components": score_info["score_components"],
                "eligible": True,
                "blocked_by_cooldown": False,
                "cooldown_until": None,
                "input_policy": policy,
                "word_meta": word_meta,
                "progress": prog,
                "timeline_stats": stats,
            }
        )

    # Start Target Practice on Word #1 with a voice_spelling word whenever one is in the set
    first_voice_idx = next(
        (i for i, it in enumerate(items) if it["input_policy"]["recommended_mode"] == "voice_spelling"),
        None,
    )
    if first_voice_idx is not None and first_voice_idx > 0:
        items.insert(0, items.pop(first_voice_idx))
        for new_pos, it in enumerate(items, start=1):
            it["position"] = new_pos

    return {
        "mode": "target_practice",
        "unit_name": resolved_unit_name,
        "school_week": resolved_school_week,
        "total_words": len(items),
        "default_input_mode": default_input_mode,
        "cold_start_simplest": False,
        "all_in_cooldown": False,
        "next_available_at": None,
        "cooldown_remaining_seconds": 0.0,
        "bucket_counts": bucket_counts,
        "items": items,
    }
