"""Import and seed Niklas's Grade 1 spelling word bank from CSV into curriculum JSON and SQLite."""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from pathlib import Path
from typing import Any

from src.core.blast_upcoming_units import BLAST_UPCOMING_CURATED, BLAST_UPCOMING_SEQUENCE
from src.core.database import DEFAULT_PROFILE_ID, Database

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUTPUT_JSON = ROOT_DIR / "curriculum" / "grade-1" / "exercises" / "spelling-words.json"
DEFAULT_DB_PATH = ROOT_DIR / "data" / "ai_tutor.db"
SECONDS_PER_DAY = 86400.0

REVERSAL_REMEDIATION_MAP: dict[str, str] = {
    "b": "rem-letter-b",
    "d": "rem-letter-d",
    "p": "rem-letter-p",
    "q": "rem-letter-q",
}

BASELINE_CORRECT_BY_LEVEL: dict[int, int] = {
    0: 0,
    1: 1,
    2: 3,
    3: 5,
    4: 7,
    5: 10,
}

BASELINE_STREAK_BY_LEVEL: dict[int, int] = {
    0: 0,
    1: 1,
    2: 2,
    3: 3,
    4: 4,
    5: 5,
}

# Early mastered school words placed at Level 5 for Niklas (remaining Weeks 7-16 stay Level 0).
WEEKS_2_TO_5_LEVEL5_WORDS: set[str] = {"go", "and", "so", "man", "hat", "he", "of", "by"}

# Exact teacher scope & sequence extracted from Ms. Allison Thomas's GICS Grade 1 Homework Menu PDFs
# (Really Great Reading — Blast Foundations, Units 1–14, Weeks 2–16).
SCHOOL_WEEK_SEQUENCE: list[dict[str, Any]] = [
    {
        "school_week": 2,
        "unit_name": "Blast Unit 1: Early Heart Words",
        "words": ["go", "can", "and", "up", "so"],
    },
    {
        "school_week": 3,
        "unit_name": "Blast Unit 2: Short a CVC",
        "words": ["man", "tan", "can", "bat", "hat", "ran", "sat", "on", "in", "he", "me", "you"],
    },
    {
        "school_week": 4,
        "unit_name": "Blast Unit 3: Short i & Short a Blends",
        "words": ["if", "lad", "raft", "fast", "fist", "sift", "last", "the", "of", "you", "and", "to"],
    },
    {
        "school_week": 5,
        "unit_name": "Blast Unit 4: Digraph sh & Short Vowels",
        "words": ["ash", "rash", "dash", "dish", "list", "fish", "flat", "the", "of", "you", "and", "to"],
    },
    {
        "school_week": 6,
        "unit_name": "Blast Unit 5: Short u CVC & Digraph sh",
        "words": ["hum", "gum", "cut", "hug", "bag", "hush", "sun", "in", "is", "for", "that", "it"],
    },
    {
        "school_week": 7,
        "unit_name": "Blast Unit 6: Digraphs th & sh",
        "words": ["thin", "thud", "moth", "bath", "math", "rush", "bash", "as", "with", "this", "they", "if"],
    },
    {
        "school_week": 8,
        "unit_name": "Blast Unit 7: Short e, Blends & Digraph sh",
        "words": ["next", "jet", "shop", "shin", "just", "kept", "cloth", "at", "be", "or", "have", "from"],
    },
    {
        "school_week": 9,
        "unit_name": "Blast Unit 8: Digraphs wh & ch",
        "words": ["whip", "chop", "when", "chat", "chin", "whiz", "inch", "one", "had", "by", "but", "not"],
    },
    {
        "school_week": 10,
        "unit_name": "Blast Unit 9: Digraph -ck",
        "words": ["sick", "neck", "pick", "peck", "sock", "shack", "check", "what", "all", "we", "were", "when"],
    },
    {
        "school_week": 12,
        "unit_name": "Blast Unit 10: Trigraphs -tch & -dge",
        "words": ["fetch", "catch", "pitch", "edge", "fudge", "bridge", "hitch", "you", "can", "said", "there", "down"],
    },
    {
        "school_week": 13,
        "unit_name": "Blast Unit 11: Double Trouble (ff, ll, ss)",
        "words": ["bill", "boss", "less", "huff", "pill", "cuff", "grass", "an", "come", "which", "she", "do"],
    },
    {
        "school_week": 14,
        "unit_name": "Blast Unit 12: Short Vowel Spelling Rules",
        "words": ["batch", "chill", "fuss", "staff", "lick", "chess", "sketch", "how", "their", "want", "will", "up"],
    },
    {
        "school_week": 15,
        "unit_name": "Blast Unit 13: 2-Sound Blends",
        "words": ["clap", "flip", "past", "snip", "soft", "thump", "press", "may", "no", "now", "came", "out"],
    },
    {
        "school_week": 16,
        "unit_name": "Blast Unit 14: Two-Syllable Closed Words",
        "words": ["cabin", "dentist", "habit", "radish", "plastic", "complex", "public", "many", "these", "then", "so", "some"],
    },
]


def _build_school_week_lookup() -> dict[str, dict[str, Any]]:
    """Map each word to its earliest (school_week, week_order, unit_name) in teacher order."""
    lookup: dict[str, dict[str, Any]] = {}
    for entry in SCHOOL_WEEK_SEQUENCE + BLAST_UPCOMING_SEQUENCE:
        sw = int(entry["school_week"])
        unit = str(entry["unit_name"])
        for pos, raw in enumerate(entry["words"], start=1):
            w = raw.strip().lower()
            if w not in lookup:
                lookup[w] = {"school_week": sw, "week_order": pos, "unit_name": unit}
    return lookup


SCHOOL_WEEK_LOOKUP: dict[str, dict[str, Any]] = _build_school_week_lookup()

# Curated Grade 1 metadata for Niklas's words: phonics chunks, tips, sentences, and mnemonics.
CURATED_WORDS: dict[str, dict[str, Any]] = {
    # --- Heart / Rule-Exception / Tricky Spelling Words with Rich Mnemonics ---
    "their": {
        "phonics_group": "heart_word_homophone",
        "phonics_chunks": ["th", "ei", "r"],
        "is_rule_exception": True,
        "teaching_tip": "Use 'their' when something belongs to people.",
        "mnemonic": {
            "trick_text": "Belongs to people! The 'i' looks like a little person standing inside th-e-i-r.",
            "icon": "👤",
            "highlight_chars": ["i"],
            "contrast_word": "there",
            "contrast_highlight": "here",
            "contrast_icon": "📍",
            "contrast_note": "'there' has 'here' inside it because it points to a place!",
        },
        "example_sentence": "The kids put on their coats.",
    },
    "there": {
        "phonics_group": "heart_word_homophone",
        "phonics_chunks": ["th", "ere"],
        "is_rule_exception": True,
        "teaching_tip": "Use 'there' to point to a place, just like 'here'.",
        "mnemonic": {
            "trick_text": "Point to a place! 'there' has the word 'here' hiding right inside t-h-e-r-e.",
            "icon": "📍",
            "highlight_chars": ["h", "e", "r", "e"],
            "contrast_word": "their",
            "contrast_highlight": "i",
            "contrast_icon": "👤",
            "contrast_note": "'their' has a little person 'i' inside because it belongs to people!",
        },
        "example_sentence": "Put your backpack over there.",
    },
    "said": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["s", "ai", "d"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: 'a' and 'i' team up in the middle to say /e/.",
        "mnemonic": {
            "trick_text": "Silly Ants In Dirt! Remember 's-a-i-d' has 'a' and 'i' hiding in the middle.",
            "icon": "💬",
            "highlight_chars": ["a", "i"],
            "contrast_word": "sad",
            "contrast_highlight": "a",
            "contrast_icon": "😢",
            "contrast_note": "Add an 'i' inside 'sad' to turn it into 'said'!",
        },
        "example_sentence": "She said hello to the puppy.",
    },
    "from": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["fr", "o", "m"],
        "is_rule_exception": True,
        "teaching_tip": "It sounds like /u/, but the middle letter is a sneaky 'o'!",
        "mnemonic": {
            "trick_text": "A gift FROM a friend has a round 'o' right in the middle: f-r-o-m!",
            "icon": "🎁",
            "highlight_chars": ["o"],
            "contrast_word": None,
            "contrast_highlight": None,
            "contrast_icon": None,
            "contrast_note": None,
        },
        "example_sentence": "This postcard is from Grandma.",
    },
    "they": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["th", "ey"],
        "is_rule_exception": True,
        "teaching_tip": "Start with the word 'the' and add 'y' at the end.",
        "mnemonic": {
            "trick_text": "THE + Y = THEY! The 'e-y' team says /ay/ at the end.",
            "icon": "👥",
            "highlight_chars": ["e", "y"],
            "contrast_word": "the",
            "contrast_highlight": "the",
            "contrast_icon": "👉",
            "contrast_note": "'they' is just 'the' with a 'y' riding on the back!",
        },
        "example_sentence": "They went to the park together.",
    },
    "some": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["s", "o", "m", "e"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: 'o' says /u/ and silent 'e' sits at the end.",
        "mnemonic": {
            "trick_text": "Share SOME cookies! Picture a round cookie 'o' and a quiet 'e' at the end: s-o-m-e.",
            "icon": "🍪",
            "highlight_chars": ["o", "e"],
            "contrast_word": "sum",
            "contrast_highlight": "u",
            "contrast_icon": "➕",
            "contrast_note": "'sum' is a math total; 'some' means a few!",
        },
        "example_sentence": "May I have some grapes, please?",
    },
    "many": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["m", "a", "n", "y"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: the 'a' sounds like short /e/, and 'y' says /ee/.",
        "mnemonic": {
            "trick_text": "MANY has the word 'man' hiding inside it, plus a 'y' at the end: man + y!",
            "icon": "✨",
            "highlight_chars": ["a", "y"],
            "contrast_word": "any",
            "contrast_highlight": "any",
            "contrast_icon": "🔢",
            "contrast_note": "Put an 'm' in front of 'any' to make 'many'!",
        },
        "example_sentence": "How many stars can you count?",
    },
    "one": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["o", "n", "e"],
        "is_rule_exception": True,
        "teaching_tip": "Even though it starts with a /w/ sound, the number 1 starts with 'o'!",
        "mnemonic": {
            "trick_text": "Number ONE starts with a big round 'o' and ends with silent 'e': o-n-e!",
            "icon": "1️⃣",
            "highlight_chars": ["o", "e"],
            "contrast_word": "won",
            "contrast_highlight": "w",
            "contrast_icon": "🏆",
            "contrast_note": "'won' starts with 'w' for Winner; 'one' is the number 1!",
        },
        "example_sentence": "I have one red apple.",
    },
    "buy": {
        "phonics_group": "heart_word_homophone",
        "phonics_chunks": ["b", "uy"],
        "is_rule_exception": True,
        "teaching_tip": "Use 'buy' when you pay money at a store—it has a silent 'u'!",
        "mnemonic": {
            "trick_text": "When YOU go to the store to BUY something, put a 'u' in the middle: b-u-y!",
            "icon": "🛒",
            "highlight_chars": ["u"],
            "contrast_word": "by",
            "contrast_highlight": "by",
            "contrast_icon": "👋",
            "contrast_note": "'by' means next to; 'buy' has a 'u' for shopping!",
        },
        "example_sentence": "Let us buy fresh apples at the market.",
    },
    "want": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["w", "a", "nt"],
        "is_rule_exception": True,
        "teaching_tip": "After 'w', the letter 'a' sounds like /o/, just like in 'water'!",
        "mnemonic": {
            "trick_text": "There is an 'ant' inside WANT! W + ant = want!",
            "icon": "🐜",
            "highlight_chars": ["a"],
            "contrast_word": "went",
            "contrast_highlight": "e",
            "contrast_icon": "🚶",
            "contrast_note": "'went' has an 'e' for yesterday; 'want' has 'a'!",
        },
        "example_sentence": "I want to read a story tonight.",
    },
    "you": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["y", "ou"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: 'o-u' together says /oo/ in 'you'.",
        "mnemonic": {
            "trick_text": "YOU has 'o' and 'u' hugging at the end: y-o-u!",
            "icon": "🫵",
            "highlight_chars": ["o", "u"],
            "contrast_word": None,
            "contrast_highlight": None,
            "contrast_icon": None,
            "contrast_note": None,
        },
        "example_sentence": "Thank you for helping me!",
    },
    "have": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["h", "a", "v", "e"],
        "is_rule_exception": True,
        "teaching_tip": "English words don't end in 'v' alone, so silent 'e' holds 'v' up while 'a' stays short!",
        "mnemonic": {
            "trick_text": "Letter 'v' needs a buddy 'e' at the end so it won't tip over: h-a-v-e!",
            "icon": "🤲",
            "highlight_chars": ["v", "e"],
            "contrast_word": None,
            "contrast_highlight": None,
            "contrast_icon": None,
            "contrast_note": None,
        },
        "example_sentence": "I have two fuzzy socks.",
    },
    "the": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["th", "e"],
        "is_rule_exception": True,
        "teaching_tip": "Start with 'th' and finish with 'e'—one of our very first sight words!",
        "mnemonic": {
            "trick_text": "T-H-E spells THE—just 'th' plus 'e'!",
            "icon": "⭐",
            "highlight_chars": ["e"],
            "contrast_word": None,
            "contrast_highlight": None,
            "contrast_icon": None,
            "contrast_note": None,
        },
        "example_sentence": "The sun is bright today.",
    },
    "to": {
        "phonics_group": "heart_word_homophone",
        "phonics_chunks": ["t", "o"],
        "is_rule_exception": True,
        "teaching_tip": "Just two letters: 't' and 'o'—the 'o' says /oo/!",
        "mnemonic": {
            "trick_text": "Going TO a place only needs one 'o': t-o!",
            "icon": "➡️",
            "highlight_chars": ["o"],
            "contrast_word": "two",
            "contrast_highlight": "w",
            "contrast_icon": "2️⃣",
            "contrast_note": "'two' has a 'w' for the number 2; 'to' is just t-o!",
        },
        "example_sentence": "We walked to the library.",
    },
    "for": {
        "phonics_group": "r_controlled_or",
        "phonics_chunks": ["f", "or"],
        "is_rule_exception": True,
        "teaching_tip": "Bossy 'r' teams up with 'o' to say /or/ in 'for'.",
        "mnemonic": {
            "trick_text": "A present FOR you has 'o-r' at the end: f-o-r!",
            "icon": "🎀",
            "highlight_chars": ["o", "r"],
            "contrast_word": "four",
            "contrast_highlight": "u",
            "contrast_icon": "4️⃣",
            "contrast_note": "'four' has a 'u' for the number 4; 'for' is for a gift!",
        },
        "example_sentence": "I drew a picture for you.",
    },
    "how": {
        "phonics_group": "diphthong_ow",
        "phonics_chunks": ["h", "ow"],
        "is_rule_exception": True,
        "teaching_tip": "The vowel team 'o-w' says /ow/ like when you stub your toe!",
        "mnemonic": {
            "trick_text": "HOW does a cow say moo? Both use 'o-w': h-o-w!",
            "icon": "❓",
            "highlight_chars": ["o", "w"],
            "contrast_word": "now",
            "contrast_highlight": "ow",
            "contrast_icon": "⏰",
            "contrast_note": "'how' and 'now' rhyme and both end with 'o-w'!",
        },
        "example_sentence": "How did you build that tower?",
    },
    "when": {
        "phonics_group": "digraph_wh",
        "phonics_chunks": ["wh", "e", "n"],
        "is_rule_exception": True,
        "teaching_tip": "Question words often start with 'wh'—don't forget the quiet 'h'!",
        "mnemonic": {
            "trick_text": "WHEN is a clock question! Put a quiet 'h' right after 'w': w-h-e-n.",
            "icon": "🕒",
            "highlight_chars": ["w", "h"],
            "contrast_word": "then",
            "contrast_highlight": "th",
            "contrast_icon": "⏭️",
            "contrast_note": "'when' starts with 'wh' to ask a time; 'then' starts with 'th'!",
        },
        "example_sentence": "When does soccer practice start?",
    },
    "these": {
        "phonics_group": "vce_long_e",
        "phonics_chunks": ["th", "e", "s", "e"],
        "is_rule_exception": True,
        "teaching_tip": "Silent 'e' at the end makes the first 'e' say its long name /ee/!",
        "mnemonic": {
            "trick_text": "THESE things right here! Two 'e's hug the 's' in t-h-e-s-e.",
            "icon": "👇",
            "highlight_chars": ["e", "s", "e"],
            "contrast_word": "this",
            "contrast_highlight": "i",
            "contrast_icon": "☝️",
            "contrast_note": "'this' is for one thing; 'these' is for more than one!",
        },
        "example_sentence": "These shiny rocks are my favorite.",
    },
    "bridge": {
        "phonics_group": "trigraph_dge",
        "phonics_chunks": ["br", "i", "dge"],
        "is_rule_exception": True,
        "teaching_tip": "Right after a short vowel, the /j/ sound is spelled 'd-g-e'!",
        "mnemonic": {
            "trick_text": "A sturdy BRIDGE needs 'd-g-e' after short 'i' so it holds up: b-r-i-d-g-e!",
            "icon": "🌉",
            "highlight_chars": ["d", "g", "e"],
            "contrast_word": "edge",
            "contrast_highlight": "dge",
            "contrast_icon": "📐",
            "contrast_note": "'bridge' and 'edge' both end with the short-vowel '-dge' team!",
        },
        "example_sentence": "We walked across the wooden bridge.",
    },
    "edge": {
        "phonics_group": "trigraph_dge",
        "phonics_chunks": ["e", "dge"],
        "is_rule_exception": True,
        "teaching_tip": "Short 'e' followed by the /j/ sound uses '-dge'!",
        "mnemonic": {
            "trick_text": "Right after short 'e', use 'd-g-e' to spell the /j/ sound: e-d-g-e!",
            "icon": "📐",
            "highlight_chars": ["d", "g", "e"],
            "contrast_word": "bridge",
            "contrast_highlight": "dge",
            "contrast_icon": "🌉",
            "contrast_note": "Just like 'bridge', 'edge' ends in '-dge'!",
        },
        "example_sentence": "Keep your cup away from the edge of the table.",
    },
    "fudge": {
        "phonics_group": "trigraph_dge",
        "phonics_chunks": ["f", "u", "dge"],
        "is_rule_exception": True,
        "teaching_tip": "After short 'u', the /j/ sound is spelled 'd-g-e'!",
        "mnemonic": {
            "trick_text": "Sweet chocolate FUDGE uses 'd-g-e' right after short 'u': f-u-d-g-e!",
            "icon": "🍫",
            "highlight_chars": ["d", "g", "e"],
            "contrast_word": "edge",
            "contrast_highlight": "dge",
            "contrast_icon": "📐",
            "contrast_note": "Both 'fudge' and 'edge' end with '-dge'!",
        },
        "example_sentence": "We made a pan of yummy fudge.",
    },
    "batch": {
        "phonics_group": "trigraph_tch",
        "phonics_chunks": ["b", "a", "tch"],
        "is_rule_exception": True,
        "teaching_tip": "Right after a short vowel, the /ch/ sound uses 't-c-h'!",
        "mnemonic": {
            "trick_text": "A fresh BATCH of cookies needs the silent 't' in '-tch' after short 'a': b-a-t-c-h!",
            "icon": "🍪",
            "highlight_chars": ["t", "c", "h"],
            "contrast_word": "fetch",
            "contrast_highlight": "tch",
            "contrast_icon": "🐶",
            "contrast_note": "Both 'batch' and 'fetch' use '-tch' right after a short vowel!",
        },
        "example_sentence": "Dad baked a warm batch of muffins.",
    },
    "fetch": {
        "phonics_group": "trigraph_tch",
        "phonics_chunks": ["f", "e", "tch"],
        "is_rule_exception": True,
        "teaching_tip": "After short 'e', spell the /ch/ sound with 't-c-h'!",
        "mnemonic": {
            "trick_text": "The dog plays FETCH—don't forget the quiet 't' in '-tch': f-e-t-c-h!",
            "icon": "🐶",
            "highlight_chars": ["t", "c", "h"],
            "contrast_word": "batch",
            "contrast_highlight": "tch",
            "contrast_icon": "🍪",
            "contrast_note": "Short vowel + /ch/ = '-tch' in 'fetch' and 'batch'!",
        },
        "example_sentence": "Our puppy loves to play fetch.",
    },
    "hitch": {
        "phonics_group": "trigraph_tch",
        "phonics_chunks": ["h", "i", "tch"],
        "is_rule_exception": True,
        "teaching_tip": "After short 'i', spell /ch/ with 't-c-h'!",
        "mnemonic": {
            "trick_text": "HITCH a wagon with 't-c-h' right after short 'i': h-i-t-c-h!",
            "icon": "🔗",
            "highlight_chars": ["t", "c", "h"],
            "contrast_word": "pitch",
            "contrast_highlight": "tch",
            "contrast_icon": "⚾",
            "contrast_note": "'hitch' and 'pitch' rhyme and both end in '-tch'!",
        },
        "example_sentence": "Let us hitch the trailer to the bike.",
    },
    "pitch": {
        "phonics_group": "trigraph_tch",
        "phonics_chunks": ["p", "i", "tch"],
        "is_rule_exception": True,
        "teaching_tip": "After short 'i', spell the /ch/ sound with 't-c-h'!",
        "mnemonic": {
            "trick_text": "PITCH the baseball—remember the 't' in '-tch' after short 'i': p-i-t-c-h!",
            "icon": "⚾",
            "highlight_chars": ["t", "c", "h"],
            "contrast_word": "hitch",
            "contrast_highlight": "tch",
            "contrast_icon": "🔗",
            "contrast_note": "Both 'pitch' and 'hitch' end with '-tch'!",
        },
        "example_sentence": "She threw a fast pitch over the plate.",
    },
    "sketch": {
        "phonics_group": "trigraph_tch",
        "phonics_chunks": ["sk", "e", "tch"],
        "is_rule_exception": True,
        "teaching_tip": "Start with the blend 'sk', then short 'e' + '-tch'!",
        "mnemonic": {
            "trick_text": "Draw a quick SKETCH with 'sk' at the start and '-tch' at the end: s-k-e-t-c-h!",
            "icon": "✏️",
            "highlight_chars": ["t", "c", "h"],
            "contrast_word": "fetch",
            "contrast_highlight": "tch",
            "contrast_icon": "🐶",
            "contrast_note": "'sketch' rhymes with 'fetch'—both end in '-tch'!",
        },
        "example_sentence": "I drew a sketch of a dinosaur.",
    },

    # --- Multi-Syllable & Stretch Phonics Words ---
    "complex": {
        "phonics_group": "two_syllable_closed",
        "phonics_chunks": ["com", "plex"],
        "teaching_tip": "Break it into two syllables: 'com' + 'plex'.",
        "example_sentence": "That Lego castle is very complex.",
        "difficulty": "stretch",
    },
    "radish": {
        "phonics_group": "two_syllable_digraph",
        "phonics_chunks": ["ra", "dish"],
        "teaching_tip": "Clap two parts: 'ra' + 'dish' (ends with 'sh').",
        "example_sentence": "We picked a crunchy red radish from the garden.",
        "difficulty": "stretch",
    },
    "habit": {
        "phonics_group": "two_syllable_closed",
        "phonics_chunks": ["ha", "bit"],
        "teaching_tip": "Break it into two parts: 'ha' + 'bit'.",
        "example_sentence": "Brushing your teeth is a healthy habit.",
        "difficulty": "standard",
    },
    "dentist": {
        "phonics_group": "two_syllable_closed",
        "phonics_chunks": ["den", "tist"],
        "teaching_tip": "Clap two syllables: 'den' + 'tist'.",
        "example_sentence": "The dentist checked my shiny teeth.",
        "difficulty": "stretch",
    },
    "cabin": {
        "phonics_group": "two_syllable_closed",
        "phonics_chunks": ["ca", "bin"],
        "teaching_tip": "Break it into two parts: 'ca' + 'bin'.",
        "example_sentence": "We stayed in a cozy wooden cabin.",
        "difficulty": "standard",
    },
    "plastic": {
        "phonics_group": "two_syllable_closed",
        "phonics_chunks": ["plas", "tic"],
        "teaching_tip": "Clap two parts: 'plas' + 'tic' (ends with 'c', not 'ck').",
        "example_sentence": "Put the empty plastic bottle in the recycling bin.",
        "difficulty": "stretch",
    },

    # --- Curated Phonics Words (CVC, Digraphs, Blends, Floss, Diphthongs) ---
    "out": {
        "phonics_group": "diphthong_ou",
        "phonics_chunks": ["ou", "t"],
        "teaching_tip": "The vowel team 'o-u' says /ow/ at the start of 'out'.",
        "example_sentence": "Let us go out to play.",
    },
    "came": {
        "phonics_group": "vce_long_a",
        "phonics_chunks": ["c", "a", "m", "e"],
        "teaching_tip": "Silent 'e' at the end makes 'a' say its long name /ay/!",
        "example_sentence": "My cousin came over for dinner.",
    },
    "now": {
        "phonics_group": "diphthong_ow",
        "phonics_chunks": ["n", "ow"],
        "teaching_tip": "Start with /n/ and add the 'o-w' team saying /ow/.",
        "example_sentence": "It is time for lunch now.",
    },
    "may": {
        "phonics_group": "vowel_team_ay",
        "phonics_chunks": ["m", "ay"],
        "teaching_tip": "Use 'ay' for the long /a/ sound at the end of a word.",
        "example_sentence": "May I borrow your green crayon?",
    },
    "press": {
        "phonics_group": "floss_double_s",
        "phonics_chunks": ["pr", "e", "ss"],
        "teaching_tip": "Blend 'pr', short 'e', and double 'ss' (the FLOSS rule!).",
        "example_sentence": "Press the green button to start.",
    },
    "thump": {
        "phonics_group": "digraph_and_blend",
        "phonics_chunks": ["th", "u", "mp"],
        "teaching_tip": "Digraph 'th' at the start and blend 'mp' at the end.",
        "example_sentence": "The heavy book landed with a loud thump.",
    },
    "soft": {
        "phonics_group": "ending_blend_ft",
        "phonics_chunks": ["s", "o", "ft"],
        "teaching_tip": "Listen for both ending sounds: /f/ and /t/ in 'soft'.",
        "example_sentence": "The kitten has very soft fur.",
    },
    "snip": {
        "phonics_group": "blend_sn",
        "phonics_chunks": ["sn", "i", "p"],
        "teaching_tip": "Slide 's' and 'n' together smoothly: /sn/ - /i/ - /p/.",
        "example_sentence": "Use scissors to snip the paper.",
    },
    "past": {
        "phonics_group": "ending_blend_st",
        "phonics_chunks": ["p", "a", "st"],
        "teaching_tip": "Sound out short 'a' and the ending blend 'st'.",
        "example_sentence": "We rode our bikes past the pond.",
    },
    "flip": {
        "phonics_group": "blend_fl",
        "phonics_chunks": ["fl", "i", "p"],
        "teaching_tip": "Blend 'f' and 'l' at the start: /fl/ - /i/ - /p/.",
        "example_sentence": "Watch the gymnast do a flip!",
    },
    "clap": {
        "phonics_group": "blend_cl",
        "phonics_chunks": ["cl", "a", "p"],
        "teaching_tip": "Blend 'c' and 'l' at the start: /cl/ - /a/ - /p/.",
        "example_sentence": "Clap your hands to the beat.",
    },
    "up": {
        "phonics_group": "vc_short_u",
        "phonics_chunks": ["u", "p"],
        "teaching_tip": "Two clear sounds: short /u/ + /p/.",
        "example_sentence": "Look up at the fluffy clouds.",
    },
    "lick": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["l", "i", "ck"],
        "teaching_tip": "Right after a short vowel, spell /k/ with 'c-k'!",
        "example_sentence": "Do not let the ice cream drip—take a lick!",
    },
    "just": {
        "phonics_group": "ending_blend_st",
        "phonics_chunks": ["j", "u", "st"],
        "teaching_tip": "Short 'u' followed by the ending blend 'st'.",
        "example_sentence": "I just finished my drawing.",
    },
    "staff": {
        "phonics_group": "floss_double_f",
        "phonics_chunks": ["st", "a", "ff"],
        "teaching_tip": "Start with 'st', short 'a', and double 'ff' (FLOSS rule!).",
        "example_sentence": "The wizard carried a tall wooden staff.",
    },
    "fuss": {
        "phonics_group": "floss_double_s",
        "phonics_chunks": ["f", "u", "ss"],
        "teaching_tip": "Short 'u' at the end of a short word doubles the 's': f-u-s-s!",
        "example_sentence": "The baby did not make a fuss.",
    },
    "chill": {
        "phonics_group": "floss_double_l",
        "phonics_chunks": ["ch", "i", "ll"],
        "teaching_tip": "Digraph 'ch', short 'i', and double 'll' (FLOSS rule!).",
        "example_sentence": "There is a cool chill in the air.",
    },
    "chop": {
        "phonics_group": "digraph_ch",
        "phonics_chunks": ["ch", "o", "p"],
        "teaching_tip": "'c' and 'h' together say /ch/, followed by short 'o' and 'p'.",
        "example_sentence": "Help me chop the carrots for soup.",
    },
    "inch": {
        "phonics_group": "digraph_ch",
        "phonics_chunks": ["i", "n", "ch"],
        "teaching_tip": "Short 'i', /n/, and the digraph 'ch' at the end.",
        "example_sentence": "The tiny caterpillar is one inch long.",
    },
    "down": {
        "phonics_group": "diphthong_ow",
        "phonics_chunks": ["d", "ow", "n"],
        "teaching_tip": "The vowel team 'o-w' says /ow/ in the middle of 'down'.",
        "example_sentence": "Slide down the big yellow slide.",
    },
    "not": {
        "phonics_group": "cvc_short_o",
        "phonics_chunks": ["n", "o", "t"],
        "teaching_tip": "Sound out three clear letters: /n/ - /o/ - /t/.",
        "example_sentence": "It is not raining anymore.",
    },
    "chat": {
        "phonics_group": "digraph_ch",
        "phonics_chunks": ["ch", "a", "t"],
        "teaching_tip": "Start with digraph 'ch', then add 'a' and 't'.",
        "example_sentence": "Friends like to chat at lunch.",
    },
    "pat": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["p", "a", "t"],
        "teaching_tip": "Sound out each letter: /p/ - /a/ - /t/.",
        "example_sentence": "Give the gentle dog a soft pat.",
    },
    "whip": {
        "phonics_group": "digraph_wh",
        "phonics_chunks": ["wh", "i", "p"],
        "teaching_tip": "Starts with the 'wh' team, then short 'i' and 'p'.",
        "example_sentence": "Whip the cream until it is fluffy.",
    },
    "had": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["h", "a", "d"],
        "teaching_tip": "Sound out three clear letters: /h/ - /a/ - /d/.",
        "example_sentence": "We had pancakes for breakfast.",
    },
    "chin": {
        "phonics_group": "digraph_ch",
        "phonics_chunks": ["ch", "i", "n"],
        "teaching_tip": "'c' and 'h' together say /ch/ like a choo-choo train.",
        "example_sentence": "Tap your chin when you think.",
    },
    "but": {
        "phonics_group": "cvc_short_u",
        "phonics_chunks": ["b", "u", "t"],
        "teaching_tip": "Sound out each letter: /b/ - /u/ - /t/.",
        "example_sentence": "I wanted to go outside, but it started to snow.",
    },
    "whiz": {
        "phonics_group": "digraph_wh",
        "phonics_chunks": ["wh", "i", "z"],
        "teaching_tip": "Starts with 'wh', then short 'i' and 'z'.",
        "example_sentence": "You are a spelling whiz!",
    },
    "or": {
        "phonics_group": "r_controlled_or",
        "phonics_chunks": ["or"],
        "teaching_tip": "Bossy 'r' teams up with 'o' to say /or/.",
        "example_sentence": "Would you like an apple or a banana?",
    },
    "with": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["w", "i", "th"],
        "teaching_tip": "Ends with the 'th' digraph: /w/ - /i/ - /th/.",
        "example_sentence": "Come play tag with us!",
    },
    "cap": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["c", "a", "p"],
        "teaching_tip": "Sound out three letters: /k/ - /a/ - /p/.",
        "example_sentence": "Put on your blue baseball cap.",
    },
    "be": {
        "phonics_group": "open_syllable_e",
        "phonics_chunks": ["b", "e"],
        "teaching_tip": "Open syllable: the 'e' at the end says its long name /ee/!",
        "example_sentence": "I will be right back!",
    },
    "jet": {
        "phonics_group": "cvc_short_e",
        "phonics_chunks": ["j", "e", "t"],
        "teaching_tip": "Sound out three letters: /j/ - /e/ - /t/.",
        "example_sentence": "The silver jet zoomed across the sky.",
    },
    "cloth": {
        "phonics_group": "blend_and_digraph",
        "phonics_chunks": ["cl", "o", "th"],
        "teaching_tip": "Blend 'cl' at the start and digraph 'th' at the end.",
        "example_sentence": "Wipe the table with a damp cloth.",
    },
    "that": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["th", "a", "t"],
        "teaching_tip": "Digraph 'th' plus short 'a' and 't'.",
        "example_sentence": "Look at that tall giraffe!",
    },
    "next": {
        "phonics_group": "ending_blend_xt",
        "phonics_chunks": ["n", "e", "xt"],
        "teaching_tip": "Listen for the /ks/ of 'x' plus /t/ at the end: n-e-x-t.",
        "example_sentence": "Who is next in line?",
    },
    "bath": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["b", "a", "th"],
        "teaching_tip": "Short 'a' followed by the digraph 'th'.",
        "example_sentence": "The muddy dog needs a warm bath.",
    },
    "bash": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["b", "a", "sh"],
        "teaching_tip": "Start with 'b', short 'a', and digraph 'sh'.",
        "example_sentence": "We had a fun birthday bash!",
    },
    "thud": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["th", "u", "d"],
        "teaching_tip": "Digraph 'th', short 'u', and 'd'.",
        "example_sentence": "The pumpkin dropped with a soft thud.",
    },
    "list": {
        "phonics_group": "ending_blend_st",
        "phonics_chunks": ["l", "i", "st"],
        "teaching_tip": "Short 'i' followed by the ending blend 'st'.",
        "example_sentence": "Check every item on our grocery list.",
    },
    "then": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["th", "e", "n"],
        "teaching_tip": "Digraph 'th' plus short 'e' and 'n'.",
        "example_sentence": "First we eat, and then we play.",
    },
    "dish": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["d", "i", "sh"],
        "teaching_tip": "Short 'i' followed by the quiet digraph 'sh'.",
        "example_sentence": "Put the clean dish on the shelf.",
    },
    "fish": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["f", "i", "sh"],
        "teaching_tip": "Short 'i' followed by the digraph 'sh'.",
        "example_sentence": "An orange fish swam in the pond.",
    },
    "this": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["th", "i", "s"],
        "teaching_tip": "Digraph 'th' plus short 'i' and 's'.",
        "example_sentence": "This book is super funny.",
    },
    "me": {
        "phonics_group": "open_syllable_e",
        "phonics_chunks": ["m", "e"],
        "teaching_tip": "Open syllable: the 'e' at the end says its long name /ee/!",
        "example_sentence": "Read this page with me.",
    },
    "moth": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["m", "o", "th"],
        "teaching_tip": "Short 'o' followed by the digraph 'th'.",
        "example_sentence": "A little moth fluttered near the porch light.",
    },
    "tan": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["t", "a", "n"],
        "teaching_tip": "Sound out three clear letters: /t/ - /a/ - /n/.",
        "example_sentence": "The puppy has soft tan ears.",
    },
    "math": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["m", "a", "th"],
        "teaching_tip": "Short 'a' followed by the digraph 'th'.",
        "example_sentence": "I love solving math puzzles.",
    },
    "brush": {
        "phonics_group": "blend_and_digraph",
        "phonics_chunks": ["br", "u", "sh"],
        "teaching_tip": "Blend 'br' at the start and digraph 'sh' at the end.",
        "example_sentence": "Brush your teeth before bed.",
    },
    "flat": {
        "phonics_group": "blend_fl",
        "phonics_chunks": ["fl", "a", "t"],
        "teaching_tip": "Blend 'fl' at the start, then short 'a' and 't'.",
        "example_sentence": "Roll the dough out flat.",
    },
    "ash": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["a", "sh"],
        "teaching_tip": "Short 'a' followed by the digraph 'sh'.",
        "example_sentence": "Grey ash cooled in the campfire.",
    },
    "rash": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["r", "a", "sh"],
        "teaching_tip": "Start with 'r', short 'a', and digraph 'sh'.",
        "example_sentence": "The lotion soothed the itchy rash.",
    },
    "dash": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["d", "a", "sh"],
        "teaching_tip": "Start with 'd', short 'a', and digraph 'sh'.",
        "example_sentence": "Let us dash to the finish line!",
    },
    "if": {
        "phonics_group": "vc_short_i",
        "phonics_chunks": ["i", "f"],
        "teaching_tip": "Two clear sounds: short /i/ + /f/.",
        "example_sentence": "We can swim if it is sunny.",
    },
    "hum": {
        "phonics_group": "cvc_short_u",
        "phonics_chunks": ["h", "u", "m"],
        "teaching_tip": "Sound out three letters: /h/ - /u/ - /m/.",
        "example_sentence": "I like to hum a happy tune.",
    },
    "gum": {
        "phonics_group": "cvc_short_u",
        "phonics_chunks": ["g", "u", "m"],
        "teaching_tip": "Sound out three letters: /g/ - /u/ - /m/.",
        "example_sentence": "She blew a pink bubble of gum.",
    },
    "cut": {
        "phonics_group": "cvc_short_u",
        "phonics_chunks": ["c", "u", "t"],
        "teaching_tip": "Sound out three letters: /k/ - /u/ - /t/.",
        "example_sentence": "Cut out the paper star carefully.",
    },
    "hug": {
        "phonics_group": "cvc_short_u",
        "phonics_chunks": ["h", "u", "g"],
        "teaching_tip": "Sound out three letters: /h/ - /u/ - /g/.",
        "example_sentence": "Give Mom a big bear hug!",
    },
    "bag": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["b", "a", "g"],
        "teaching_tip": "Sound out three clear letters: /b/ - /a/ - /g/.",
        "example_sentence": "Pack your snack inside your bag.",
    },
    "is": {
        "phonics_group": "vc_short_i",
        "phonics_chunks": ["i", "s"],
        "teaching_tip": "Short 'i' plus 's' (the 's' buzzes like /z/!).",
        "example_sentence": "My cat is very sleepy.",
    },
    "sun": {
        "phonics_group": "cvc_short_u",
        "phonics_chunks": ["s", "u", "n"],
        "teaching_tip": "Sound out three letters: /s/ - /u/ - /n/.",
        "example_sentence": "The warm sun shines in the morning.",
    },
    "hush": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["h", "u", "sh"],
        "teaching_tip": "Short 'u' followed by the quiet digraph 'sh'.",
        "example_sentence": "Hush, the baby bird is sleeping.",
    },
    "off": {
        "phonics_group": "floss_double_f",
        "phonics_chunks": ["o", "ff"],
        "teaching_tip": "Short 'o' with double 'ff' at the end!",
        "example_sentence": "Turn off the light when you leave.",
    },
    "can": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["c", "a", "n"],
        "teaching_tip": "Sound out three letters: /k/ - /a/ - /n/.",
        "example_sentence": "You can do hard things!",
    },
    "as": {
        "phonics_group": "vc_short_a",
        "phonics_chunks": ["a", "s"],
        "teaching_tip": "Short 'a' plus 's' (buzzing like /z/).",
        "example_sentence": "He ran as fast as a cheetah.",
    },
    "ran": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["r", "a", "n"],
        "teaching_tip": "Sound out three letters: /r/ - /a/ - /n/.",
        "example_sentence": "The dog ran across the grass.",
    },
    "bat": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["b", "a", "t"],
        "teaching_tip": "Sound out three letters: /b/ - /a/ - /t/.",
        "example_sentence": "Swing the baseball bat!",
    },
    "raft": {
        "phonics_group": "ending_blend_ft",
        "phonics_chunks": ["r", "a", "ft"],
        "teaching_tip": "Short 'a' followed by the ending blend 'ft'.",
        "example_sentence": "We floated down the river on a raft.",
    },
    "fist": {
        "phonics_group": "ending_blend_st",
        "phonics_chunks": ["f", "i", "st"],
        "teaching_tip": "Short 'i' followed by the ending blend 'st'.",
        "example_sentence": "Give me a friendly fist bump!",
    },
    "last": {
        "phonics_group": "ending_blend_st",
        "phonics_chunks": ["l", "a", "st"],
        "teaching_tip": "Short 'a' followed by the ending blend 'st'.",
        "example_sentence": "This is the last piece of the puzzle.",
    },
    "sift": {
        "phonics_group": "ending_blend_ft",
        "phonics_chunks": ["s", "i", "ft"],
        "teaching_tip": "Short 'i' followed by the ending blend 'ft'.",
        "example_sentence": "Sift the flour into the mixing bowl.",
    },
    "it": {
        "phonics_group": "vc_short_i",
        "phonics_chunks": ["i", "t"],
        "teaching_tip": "Two clear sounds: short /i/ + /t/.",
        "example_sentence": "Pass it over here!",
    },
    "on": {
        "phonics_group": "vc_short_o",
        "phonics_chunks": ["o", "n"],
        "teaching_tip": "Two clear sounds: short /o/ + /n/.",
        "example_sentence": "The frog sat on a log.",
    },
    "lad": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["l", "a", "d"],
        "teaching_tip": "Sound out three letters: /l/ - /a/ - /d/.",
        "example_sentence": "The young lad carried a basket of apples.",
    },
    "fast": {
        "phonics_group": "ending_blend_st",
        "phonics_chunks": ["f", "a", "st"],
        "teaching_tip": "Short 'a' followed by the ending blend 'st'.",
        "example_sentence": "The red race car is super fast.",
    },
    "in": {
        "phonics_group": "vc_short_i",
        "phonics_chunks": ["i", "n"],
        "teaching_tip": "Two clear sounds: short /i/ + /n/.",
        "example_sentence": "Put your crayons in the box.",
    },
    "sat": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["s", "a", "t"],
        "teaching_tip": "Sound out three letters: /s/ - /a/ - /t/.",
        "example_sentence": "The cat sat on the warm mat.",
    },
    "end": {
        "phonics_group": "ending_blend_nd",
        "phonics_chunks": ["e", "nd"],
        "teaching_tip": "Short 'e' followed by the ending blend 'nd'.",
        "example_sentence": "We reached the end of the story!",
    },

    # --- 42 Curated School Words from Allison Thomas's Week 2-16 Homework Menu PDFs ---
    "go": {
        "phonics_group": "open_syllable_o",
        "phonics_chunks": ["g", "o"],
        "is_rule_exception": False,
        "teaching_tip": "Open syllable: the 'o' at the end says its long name /oh/!",
        "example_sentence": "Let us go to the park!",
    },
    "and": {
        "phonics_group": "ending_blend_nd",
        "phonics_chunks": ["a", "nd"],
        "teaching_tip": "Short 'a' followed by the ending blend 'nd'.",
        "example_sentence": "I like peanut butter and jelly.",
    },
    "so": {
        "phonics_group": "open_syllable_o",
        "phonics_chunks": ["s", "o"],
        "teaching_tip": "Open syllable: the 'o' at the end says its long name /oh/!",
        "example_sentence": "The puppy is so fluffy!",
    },
    "man": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["m", "a", "n"],
        "teaching_tip": "Sound out three clear letters: /m/ - /a/ - /n/.",
        "example_sentence": "The tall man waved hello.",
    },
    "hat": {
        "phonics_group": "cvc_short_a",
        "phonics_chunks": ["h", "a", "t"],
        "teaching_tip": "Sound out three clear letters: /h/ - /a/ - /t/.",
        "example_sentence": "Put on your warm winter hat.",
    },
    "he": {
        "phonics_group": "open_syllable_e",
        "phonics_chunks": ["h", "e"],
        "teaching_tip": "Open syllable: the 'e' at the end says its long name /ee/!",
        "example_sentence": "He loves to ride his scooter.",
    },
    "of": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["o", "f"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: 'o' sounds like /u/ and 'f' sounds like /v/—only one 'f'!",
        "mnemonic": {
            "trick_text": "A cup OF milk uses 'o' and one sneaky 'f' that sounds like /v/: o-f!",
            "icon": "🥛",
            "highlight_chars": ["o", "f"],
            "contrast_word": "off",
            "contrast_highlight": "ff",
            "contrast_icon": "💡",
            "contrast_note": "Turn OFF the light has two 'f's; a cup OF milk has just one 'f'!",
        },
        "example_sentence": "I ate a bowl of strawberries.",
    },
    "thin": {
        "phonics_group": "digraph_th",
        "phonics_chunks": ["th", "i", "n"],
        "teaching_tip": "Digraph 'th' plus short 'i' and 'n'.",
        "example_sentence": "Cut a thin slice of apple.",
    },
    "rush": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["r", "u", "sh"],
        "teaching_tip": "Short 'u' followed by the quiet digraph 'sh'.",
        "example_sentence": "Do not rush—take your time!",
    },
    "shop": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["sh", "o", "p"],
        "teaching_tip": "Start with digraph 'sh', then add short 'o' and 'p'.",
        "example_sentence": "We walked to the little toy shop.",
    },
    "shin": {
        "phonics_group": "digraph_sh",
        "phonics_chunks": ["sh", "i", "n"],
        "teaching_tip": "Digraph 'sh' plus short 'i' and 'n'.",
        "example_sentence": "Wear shin guards when you play soccer.",
    },
    "kept": {
        "phonics_group": "ending_blend_pt",
        "phonics_chunks": ["k", "e", "pt"],
        "teaching_tip": "Start with 'k' before 'e', then listen for both ending sounds /p/ and /t/!",
        "example_sentence": "She kept the shiny shell in her pocket.",
    },
    "at": {
        "phonics_group": "vc_short_a",
        "phonics_chunks": ["a", "t"],
        "teaching_tip": "Two clear sounds: short /a/ + /t/.",
        "example_sentence": "Look at the rainbow!",
    },
    "by": {
        "phonics_group": "heart_word_homophone",
        "phonics_chunks": ["b", "y"],
        "is_rule_exception": True,
        "teaching_tip": "Here 'y' at the end of a tiny word says long /i/!",
        "mnemonic": {
            "trick_text": "Sit right BY me—just two letters: b-y!",
            "icon": "👋",
            "highlight_chars": ["y"],
            "contrast_word": "buy",
            "contrast_highlight": "u",
            "contrast_icon": "🛒",
            "contrast_note": "'buy' has a 'u' for shopping; 'by' means next to!",
        },
        "example_sentence": "The cat slept by the warm fire.",
    },
    "sick": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["s", "i", "ck"],
        "teaching_tip": "Right after short 'i', spell /k/ with 'c-k'!",
        "example_sentence": "Stay home and rest when you feel sick.",
    },
    "neck": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["n", "e", "ck"],
        "teaching_tip": "Right after short 'e', spell /k/ with 'c-k'!",
        "example_sentence": "A giraffe has a very long neck.",
    },
    "pick": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["p", "i", "ck"],
        "teaching_tip": "Right after short 'i', spell /k/ with 'c-k'!",
        "example_sentence": "Pick your favorite book for bedtime.",
    },
    "peck": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["p", "e", "ck"],
        "teaching_tip": "Right after short 'e', spell /k/ with 'c-k'!",
        "example_sentence": "The little bird gave the seeds a peck.",
    },
    "sock": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["s", "o", "ck"],
        "teaching_tip": "Right after short 'o', spell /k/ with 'c-k'!",
        "example_sentence": "I found my missing blue sock!",
    },
    "shack": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["sh", "a", "ck"],
        "teaching_tip": "Digraph 'sh' at the start, short 'a', and 'c-k' at the end!",
        "example_sentence": "We bought lemonade at the beach shack.",
    },
    "check": {
        "phonics_group": "digraph_ck",
        "phonics_chunks": ["ch", "e", "ck"],
        "teaching_tip": "Digraph 'ch' at the start, short 'e', and 'c-k' at the end!",
        "example_sentence": "Check your work before you turn it in.",
    },
    "what": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["wh", "a", "t"],
        "is_rule_exception": True,
        "teaching_tip": "Question word starting with 'wh'—and the 'a' sounds like /u/!",
        "mnemonic": {
            "trick_text": "WHAT is inside the hat? Put 'w' in front of 'hat': w + hat = what!",
            "icon": "🎩",
            "highlight_chars": ["w", "h", "a"],
            "contrast_word": "hat",
            "contrast_highlight": "hat",
            "contrast_icon": "🧢",
            "contrast_note": "'what' has the whole word 'hat' hiding right inside it!",
        },
        "example_sentence": "What is your favorite animal?",
    },
    "all": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["a", "ll"],
        "is_rule_exception": True,
        "teaching_tip": "Before double 'll', the 'a' says /aw/ like in 'ball' and 'tall'!",
        "mnemonic": {
            "trick_text": "ALL of us play ball! Remember 'a' + double 'll': a-l-l!",
            "icon": "🌟",
            "highlight_chars": ["a", "l", "l"],
            "contrast_word": None,
            "contrast_highlight": None,
            "contrast_icon": None,
            "contrast_note": None,
        },
        "example_sentence": "We ate all of the popcorn.",
    },
    "we": {
        "phonics_group": "open_syllable_e",
        "phonics_chunks": ["w", "e"],
        "teaching_tip": "Open syllable: the 'e' at the end says its long name /ee/!",
        "example_sentence": "We built a giant snow fort.",
    },
    "were": {
        "phonics_group": "heart_word_homophone",
        "phonics_chunks": ["w", "er", "e"],
        "is_rule_exception": True,
        "teaching_tip": "The middle 'er' makes /er/ and the final 'e' is silent.",
        "mnemonic": {
            "trick_text": "No 'h' in 'were'! We WERE happy together: w-e-r-e.",
            "icon": "⏳",
            "highlight_chars": ["e", "r", "e"],
            "contrast_word": "where",
            "contrast_highlight": "here",
            "contrast_icon": "📍",
            "contrast_note": "'where' has 'here' inside it for a place; 'were' has no 'h'!",
        },
        "example_sentence": "We were excited for recess.",
    },
    "catch": {
        "phonics_group": "trigraph_tch",
        "phonics_chunks": ["c", "a", "tch"],
        "is_rule_exception": True,
        "teaching_tip": "Right after short 'a', spell the /ch/ sound with 't-c-h'!",
        "mnemonic": {
            "trick_text": "CATCH the ball—put a 'c' in front of 'a-t-c-h' with the quiet 't': c-a-t-c-h!",
            "icon": "🧤",
            "highlight_chars": ["t", "c", "h"],
            "contrast_word": "batch",
            "contrast_highlight": "tch",
            "contrast_icon": "🍪",
            "contrast_note": "Both 'catch' and 'batch' end with '-tch' after short 'a'!",
        },
        "example_sentence": "Let us play catch in the yard.",
    },
    "bill": {
        "phonics_group": "floss_double_l",
        "phonics_chunks": ["b", "i", "ll"],
        "teaching_tip": "Double Trouble (FLOSS rule): short 'i' doubles the 'l' at the end!",
        "example_sentence": "The duck has a flat yellow bill.",
    },
    "boss": {
        "phonics_group": "floss_double_s",
        "phonics_chunks": ["b", "o", "ss"],
        "teaching_tip": "Double Trouble (FLOSS rule): short 'o' doubles the 's' at the end!",
        "example_sentence": "You are the boss of your own choices.",
    },
    "less": {
        "phonics_group": "floss_double_s",
        "phonics_chunks": ["l", "e", "ss"],
        "teaching_tip": "Double Trouble (FLOSS rule): short 'e' doubles the 's' at the end!",
        "example_sentence": "Five is less than eight.",
    },
    "huff": {
        "phonics_group": "floss_double_f",
        "phonics_chunks": ["h", "u", "ff"],
        "teaching_tip": "Double Trouble (FLOSS rule): short 'u' doubles the 'f' at the end!",
        "example_sentence": "The wolf will huff and puff!",
    },
    "pill": {
        "phonics_group": "floss_double_l",
        "phonics_chunks": ["p", "i", "ll"],
        "teaching_tip": "Double Trouble (FLOSS rule): short 'i' doubles the 'l' at the end!",
        "example_sentence": "The doctor gave the puppy a tiny vitamin pill.",
    },
    "cuff": {
        "phonics_group": "floss_double_f",
        "phonics_chunks": ["c", "u", "ff"],
        "teaching_tip": "Double Trouble (FLOSS rule): short 'u' doubles the 'f' at the end!",
        "example_sentence": "Roll up the cuff of your sleeve before painting.",
    },
    "grass": {
        "phonics_group": "floss_double_s",
        "phonics_chunks": ["gr", "a", "ss"],
        "teaching_tip": "Blend 'gr', short 'a', and double 'ss' (Double Trouble!).",
        "example_sentence": "The green grass feels tickly on bare feet.",
    },
    "an": {
        "phonics_group": "vc_short_a",
        "phonics_chunks": ["a", "n"],
        "teaching_tip": "Two clear sounds: short /a/ + /n/.",
        "example_sentence": "I saw an elephant at the zoo.",
    },
    "come": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["c", "o", "m", "e"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: 'o' says /u/ and silent 'e' sits at the end—just like 'some'!",
        "mnemonic": {
            "trick_text": "COME rhymes with SOME! Both use 'o-m-e': c-o-m-e!",
            "icon": "🏃",
            "highlight_chars": ["o", "e"],
            "contrast_word": "some",
            "contrast_highlight": "ome",
            "contrast_icon": "🍪",
            "contrast_note": "'come' and 'some' both end in '-ome'!",
        },
        "example_sentence": "Come see the caterpillar I found!",
    },
    "which": {
        "phonics_group": "digraph_wh",
        "phonics_chunks": ["wh", "i", "ch"],
        "is_rule_exception": True,
        "teaching_tip": "Question word starting with 'wh' and ending with 'ch' (no 't'!).",
        "mnemonic": {
            "trick_text": "WHICH one do you pick? Start with question 'wh' and end with 'ch': w-h-i-c-h!",
            "icon": "🤔",
            "highlight_chars": ["w", "h", "c", "h"],
            "contrast_word": "when",
            "contrast_highlight": "wh",
            "contrast_icon": "🕒",
            "contrast_note": "Question words 'which' and 'when' both start with 'wh'!",
        },
        "example_sentence": "Which ice cream flavor do you want?",
    },
    "she": {
        "phonics_group": "open_syllable_e",
        "phonics_chunks": ["sh", "e"],
        "teaching_tip": "Digraph 'sh' plus open-syllable 'e' saying long /ee/!",
        "example_sentence": "She painted a bright yellow sun.",
    },
    "do": {
        "phonics_group": "heart_word",
        "phonics_chunks": ["d", "o"],
        "is_rule_exception": True,
        "teaching_tip": "Heart word: just two letters 'd' and 'o'—the 'o' says /oo/ like in 'to'!",
        "mnemonic": {
            "trick_text": "DO rhymes with TO! Just one 'o' at the end: d-o!",
            "icon": "✅",
            "highlight_chars": ["o"],
            "contrast_word": "to",
            "contrast_highlight": "o",
            "contrast_icon": "➡️",
            "contrast_note": "'do' and 'to' both use a single 'o' for the /oo/ sound!",
        },
        "example_sentence": "What do you want to build next?",
    },
    "chess": {
        "phonics_group": "floss_double_s",
        "phonics_chunks": ["ch", "e", "ss"],
        "teaching_tip": "Digraph 'ch', short 'e', and double 'ss' (FLOSS rule!).",
        "example_sentence": "Grandpa taught me how to play chess.",
    },
    "will": {
        "phonics_group": "floss_double_l",
        "phonics_chunks": ["w", "i", "ll"],
        "teaching_tip": "Short 'i' with double 'll' at the end (FLOSS rule!).",
        "example_sentence": "We will read two chapters tonight.",
    },
    "no": {
        "phonics_group": "open_syllable_o",
        "phonics_chunks": ["n", "o"],
        "teaching_tip": "Open syllable: the 'o' at the end says its long name /oh/!",
        "example_sentence": "There are no clouds in the sky today.",
    },
    "public": {
        "phonics_group": "two_syllable_closed",
        "phonics_chunks": ["pub", "lic"],
        "teaching_tip": "Clap two syllables: 'pub' + 'lic' (ends with 'c', not 'ck'!).",
        "example_sentence": "We checked out books at the public library.",
        "difficulty": "stretch",
    },
}


def _header_to_level(header: str) -> int:
    clean = header.strip().lower()
    if "mastery" in clean:
        return 5
    match = re.search(r"(\d+)", clean)
    if match:
        return max(0, min(5, int(match.group(1))))
    raise ValueError(f"Unrecognized level column header: {header!r}")


def parse_niklas_csv(csv_path: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Parse Niklas's CSV into deduplicated word records keeping the highest mastery level."""
    seen: dict[str, dict[str, Any]] = {}
    duplicates: dict[str, dict[str, Any]] = {}
    order_counter = 0

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        headers = next(reader, None)
        if not headers:
            raise ValueError(f"CSV file {csv_path} is empty")
        col_levels = [_header_to_level(h) for h in headers]

        for row in reader:
            for col_idx, raw_cell in enumerate(row):
                if col_idx >= len(col_levels):
                    continue
                word = raw_cell.strip().lower()
                if not word:
                    continue
                lvl = col_levels[col_idx]
                if word not in seen:
                    seen[word] = {
                        "word": word,
                        "mastery_level": lvl,
                        "seen_levels": [lvl],
                        "first_order": order_counter,
                    }
                    order_counter += 1
                else:
                    rec = seen[word]
                    rec["seen_levels"].append(lvl)
                    if lvl > rec["mastery_level"]:
                        rec["mastery_level"] = lvl
                    duplicates[word] = {
                        "kept_level": rec["mastery_level"],
                        "seen_levels": list(rec["seen_levels"]),
                    }

    # Sort deterministically by mastery_level ascending, then original CSV encounter order
    records = sorted(seen.values(), key=lambda r: (r["mastery_level"], r["first_order"]))
    return records, duplicates


def _infer_difficulty(word: str, override: dict[str, Any]) -> str:
    if override.get("difficulty"):
        return str(override["difficulty"])
    if len(word) >= 6:
        return "stretch"
    if len(word) <= 3:
        return "easier"
    return "standard"


def _detect_reversals(word: str) -> tuple[list[str], str | None]:
    reversals: list[str] = []
    for ch in word.lower():
        if ch in REVERSAL_REMEDIATION_MAP and ch not in reversals:
            reversals.append(ch)
    remediation_id = REVERSAL_REMEDIATION_MAP[reversals[0]] if reversals else None
    return reversals, remediation_id


def _default_paper_hint(word: str, reversals: list[str]) -> str:
    if "b" in reversals and "d" in reversals:
        return f"Write '{word}' neatly—check that 'b' faces right and 'd' faces left."
    if "b" in reversals:
        return f"Write '{word}' neatly on the line—remember 'b' goes bat down, then ball on the right."
    if "d" in reversals:
        return f"Write '{word}' neatly on the line—make a round 'c' first for 'd', then go up and down."
    if "p" in reversals:
        return f"Write '{word}' neatly on the line with 'p' dipping below and curving right."
    if "q" in reversals:
        return f"Write '{word}' neatly on the line with 'q' curving left and a tiny tail right."
    return f"Write '{word}' neatly on the line with even spacing."


def build_word_entry(
    word: str,
    *,
    source: str = "niklas_box_drive",
    source_week: str | None = None,
) -> dict[str, Any]:
    """Construct a schema-valid spelling word entry for Grade 1."""
    clean = word.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", clean).strip("-")
    override = CURATED_WORDS.get(clean) or BLAST_UPCOMING_CURATED.get(clean) or {}
    reversals, remediation_id = _detect_reversals(clean)
    difficulty = _infer_difficulty(clean, override)
    sentence = override.get("example_sentence") or f"Let us spell the word {clean} together."
    read_aloud = override.get("read_aloud_text") or f"Spell the word {clean}. {sentence} {clean}."
    chunks = list(override.get("phonics_chunks") or [clean])
    is_exception = bool(override.get("is_rule_exception", False))
    teaching_tip = override.get("teaching_tip") or f"Sound out each part of '{clean}' carefully."
    phonics_group = override.get("phonics_group") or ("heart_word" if is_exception else "grade1_phonics")

    week_info = SCHOOL_WEEK_LOOKUP.get(clean)
    return {
        "word_id": f"g1-sp-{slug}",
        "word": clean,
        "skill_id": "ela.spelling.grade1_core",
        "source": source,
        "source_week": source_week or (f"Week {week_info['school_week']}" if week_info else None),
        "school_week": week_info["school_week"] if week_info else None,
        "week_order": week_info["week_order"] if week_info else None,
        "unit_name": week_info["unit_name"] if week_info else "Niklas Box Extra",
        "phonics_group": phonics_group,
        "phonics_chunks": chunks,
        "is_rule_exception": is_exception,
        "teaching_tip": teaching_tip,
        "mnemonic": override.get("mnemonic"),
        "example_sentence": sentence,
        "read_aloud_text": read_aloud,
        "difficulty": difficulty,
        "watch_reversals": reversals,
        "remediation_id": remediation_id,
        "paper_layout_hint": override.get("paper_layout_hint") or _default_paper_hint(clean, reversals),
    }


def merge_school_words_into_bank(
    school_word_weeks: dict[str, list[str]],
    *,
    output_json_path: Path = DEFAULT_OUTPUT_JSON,
    db_path: Path | None = DEFAULT_DB_PATH,
    profile_id: str = DEFAULT_PROFILE_ID,
    grade_level: int = 1,
    source: str = "school_email:Allison Thomas",
    level_overrides: dict[str, int] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Append missing school words into spelling-words.json and seed them for Niklas (Weeks 2-5 at Level 5, Weeks 7-16 at Level 0)."""
    current_ts = time.time() if now is None else float(now)
    overrides = {w: 5 for w in WEEKS_2_TO_5_LEVEL5_WORDS}
    if level_overrides:
        overrides.update({k.strip().lower(): int(v) for k, v in level_overrides.items()})

    with output_json_path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)

    existing_words = {str(w["word"]).strip().lower() for w in payload.get("words", [])}
    added_entries: list[dict[str, Any]] = []
    for raw_word, weeks in school_word_weeks.items():
        w = raw_word.strip().lower()
        if not w or w in existing_words:
            continue
        entry = build_word_entry(w, source=source, source_week=", ".join(weeks))
        payload["words"].append(entry)
        existing_words.add(w)
        added_entries.append(entry)

    if added_entries:
        with output_json_path.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")

    seeded_new = 0
    if db_path is not None and added_entries:
        db = Database(db_path)
        existing_prog = db.list_spelling_progress(grade_level, profile_id=profile_id)
        backdated_introduced = current_ts - (5.0 * SECONDS_PER_DAY)
        backdated_level_changed = current_ts - (4.0 * SECONDS_PER_DAY)
        backdated_attempt = current_ts - (3.0 * SECONDS_PER_DAY)

        to_seed: list[dict[str, Any]] = []
        for entry in added_entries:
            if entry["word_id"] in existing_prog:
                continue
            lvl = max(0, min(5, int(overrides.get(entry["word"], 0))))
            if lvl == 0:
                to_seed.append(
                    {
                        "word_id": entry["word_id"],
                        "word": entry["word"],
                        "mastery_level": 0,
                        "correct_count": 0,
                        "incorrect_count": 0,
                        "current_streak": 0,
                        "best_streak": 0,
                        "effort_tokens_earned": 0,
                        "needs_reteach": False,
                        "introduced_at": None,
                        "last_attempted_at": None,
                        "last_correct_at": None,
                        "last_incorrect_at": None,
                        "next_review_at": None,
                        "level_changed_at": None,
                    }
                )
            else:
                to_seed.append(
                    {
                        "word_id": entry["word_id"],
                        "word": entry["word"],
                        "mastery_level": lvl,
                        "correct_count": BASELINE_CORRECT_BY_LEVEL[lvl],
                        "incorrect_count": 0,
                        "current_streak": BASELINE_STREAK_BY_LEVEL[lvl],
                        "best_streak": BASELINE_STREAK_BY_LEVEL[lvl],
                        "effort_tokens_earned": 0,
                        "needs_reteach": False,
                        "introduced_at": backdated_introduced,
                        "last_attempted_at": backdated_attempt,
                        "last_correct_at": backdated_attempt,
                        "last_incorrect_at": None,
                        "next_review_at": current_ts,
                        "level_changed_at": backdated_level_changed,
                    }
                )
        if to_seed:
            seeded_new = db.set_profile_word_levels(
                profile_id,
                grade_level,
                to_seed,
                reset_existing=False,
            )

    return {
        "added_count": len(added_entries),
        "added_words": [e["word"] for e in added_entries],
        "seeded_count": seeded_new,
        "total_bank_words": len(payload["words"]),
    }


def apply_teacher_order_to_bank(
    *,
    output_json_path: Path = DEFAULT_OUTPUT_JSON,
) -> dict[str, Any]:
    """Attach school_week/week_order/unit_name metadata and sort spelling-words.json in exact teacher order."""
    with output_json_path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)

    diff_rank = {"easier": 0, "standard": 1, "stretch": 2}
    updated_words: list[dict[str, Any]] = []
    for idx, entry in enumerate(payload.get("words", [])):
        clean = str(entry["word"]).strip().lower()
        info = SCHOOL_WEEK_LOOKUP.get(clean)
        enriched = dict(entry)
        if info:
            enriched["school_week"] = info["school_week"]
            enriched["week_order"] = info["week_order"]
            enriched["unit_name"] = info["unit_name"]
            if not enriched.get("source_week"):
                enriched["source_week"] = f"Week {info['school_week']}"
        else:
            enriched["school_week"] = None
            enriched["week_order"] = None
            enriched["unit_name"] = "Niklas Box Extra"
        updated_words.append((idx, enriched))

    updated_words.sort(
        key=lambda pair: (
            0 if pair[1]["school_week"] is not None else 1,
            pair[1]["school_week"] if pair[1]["school_week"] is not None else 9999,
            pair[1]["week_order"] if pair[1]["week_order"] is not None else 9999,
            diff_rank.get(str(pair[1].get("difficulty", "standard")).lower(), 1),
            len(str(pair[1]["word"])),
            pair[0],
        )
    )
    payload["words"] = [w for _, w in updated_words]

    with output_json_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    with_week = sum(1 for w in payload["words"] if w["school_week"] is not None)
    without_week = len(payload["words"]) - with_week
    return {
        "total_words": len(payload["words"]),
        "with_school_week": with_week,
        "without_school_week": without_week,
    }


def merge_blast_upcoming_units(
    *,
    output_json_path: Path = DEFAULT_OUTPUT_JSON,
    db_path: Path | None = DEFAULT_DB_PATH,
    profile_id: str = DEFAULT_PROFILE_ID,
    grade_level: int = 1,
    source: str = "blast_foundations_upcoming",
) -> dict[str, Any]:
    """Append Blast Foundations Units 15-25 (school_week 19..29) to spelling-words.json and seed at Level 0 for Niklas."""
    with output_json_path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)

    existing_words = {str(w["word"]).strip().lower() for w in payload.get("words", [])}
    added_entries: list[dict[str, Any]] = []
    per_unit_counts: dict[str, int] = {}

    for unit_def in BLAST_UPCOMING_SEQUENCE:
        sw = int(unit_def["school_week"])
        unit_name = str(unit_def["unit_name"])
        unit_added = 0
        for pos, raw in enumerate(unit_def["words"], start=1):
            w = raw.strip().lower()
            if not w or w in existing_words:
                continue
            entry = build_word_entry(w, source=source, source_week=f"Week {sw}")
            entry["school_week"] = sw
            entry["week_order"] = pos
            entry["unit_name"] = unit_name
            payload["words"].append(entry)
            existing_words.add(w)
            added_entries.append(entry)
            unit_added += 1
        per_unit_counts[f"Week {sw} ({unit_name})"] = unit_added

    if added_entries:
        with output_json_path.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")

    order_summary = apply_teacher_order_to_bank(output_json_path=output_json_path)

    seeded_new = 0
    if db_path is not None and added_entries:
        db = Database(db_path)
        existing_prog = db.list_spelling_progress(grade_level, profile_id=profile_id)
        to_seed = [
            {
                "word_id": entry["word_id"],
                "word": entry["word"],
                "mastery_level": 0,
                "correct_count": 0,
                "incorrect_count": 0,
                "current_streak": 0,
                "best_streak": 0,
                "effort_tokens_earned": 0,
                "needs_reteach": False,
                "introduced_at": None,
                "last_attempted_at": None,
                "last_correct_at": None,
                "last_incorrect_at": None,
                "next_review_at": None,
                "level_changed_at": None,
            }
            for entry in added_entries
            if entry["word_id"] not in existing_prog
        ]
        if to_seed:
            seeded_new = db.set_profile_word_levels(
                profile_id,
                grade_level,
                to_seed,
                reset_existing=False,
            )

    return {
        "added_count": len(added_entries),
        "seeded_level0_count": seeded_new,
        "per_unit_counts": per_unit_counts,
        **order_summary,
    }


def seed_niklas_from_csv(
    csv_path: Path,
    *,
    output_json_path: Path = DEFAULT_OUTPUT_JSON,
    db_path: Path | None = DEFAULT_DB_PATH,
    profile_id: str = DEFAULT_PROFILE_ID,
    grade_level: int = 1,
    source: str = "niklas_box_drive",
    now: float | None = None,
) -> dict[str, Any]:
    """Write Grade 1 spelling-words.json and refresh SQLite progress for Niklas from CSV."""
    current_ts = time.time() if now is None else float(now)
    records, duplicates = parse_niklas_csv(csv_path)

    word_entries = [build_word_entry(r["word"], source=source) for r in records]
    bank_payload = {
        "grade_level": grade_level,
        "file_id": "spelling-words",
        "words": word_entries,
    }
    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    with output_json_path.open("w", encoding="utf-8") as fh:
        json.dump(bank_payload, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    level_counts: dict[int, int] = {lvl: 0 for lvl in range(6)}
    for r in records:
        level_counts[r["mastery_level"]] += 1

    seeded_count = 0
    if db_path is not None:
        db = Database(db_path)
        if db.get_profile(profile_id) is None:
            db.create_profile(profile_id.title(), profile_id=profile_id, grade_level=grade_level)

        # Clear ONLY this profile's old attempts & lessons cleanly (preserve other profiles!)
        with db.connect() as conn:
            conn.execute(
                "DELETE FROM spelling_attempts WHERE profile_id = ? AND grade_level = ?",
                (profile_id, grade_level),
            )
            conn.execute(
                "DELETE FROM spelling_lessons WHERE profile_id = ? AND grade_level = ?",
                (profile_id, grade_level),
            )

        backdated_introduced = current_ts - (5.0 * SECONDS_PER_DAY)
        backdated_level_changed = current_ts - (4.0 * SECONDS_PER_DAY)
        backdated_attempt = current_ts - (3.0 * SECONDS_PER_DAY)  # 72h ago -> past all cooldowns (max 48h)

        word_levels_payload: list[dict[str, Any]] = []
        for rec, entry in zip(records, word_entries):
            lvl = int(rec["mastery_level"])
            if lvl == 0:
                word_levels_payload.append(
                    {
                        "word_id": entry["word_id"],
                        "word": entry["word"],
                        "mastery_level": 0,
                        "correct_count": 0,
                        "incorrect_count": 0,
                        "current_streak": 0,
                        "best_streak": 0,
                        "effort_tokens_earned": 0,
                        "needs_reteach": False,
                        "introduced_at": None,
                        "last_attempted_at": None,
                        "last_correct_at": None,
                        "last_incorrect_at": None,
                        "next_review_at": None,
                        "level_changed_at": None,
                    }
                )
            else:
                word_levels_payload.append(
                    {
                        "word_id": entry["word_id"],
                        "word": entry["word"],
                        "mastery_level": lvl,
                        "correct_count": BASELINE_CORRECT_BY_LEVEL[lvl],
                        "incorrect_count": 0,
                        "current_streak": BASELINE_STREAK_BY_LEVEL[lvl],
                        "best_streak": BASELINE_STREAK_BY_LEVEL[lvl],
                        "effort_tokens_earned": 0,
                        "needs_reteach": False,
                        "introduced_at": backdated_introduced,
                        "last_attempted_at": backdated_attempt,
                        "last_correct_at": backdated_attempt,
                        "last_incorrect_at": None,
                        "next_review_at": current_ts,
                        "level_changed_at": backdated_level_changed,
                    }
                )

        seeded_count = db.set_profile_word_levels(
            profile_id,
            grade_level,
            word_levels_payload,
            reset_existing=True,
        )

    return {
        "total_unique_words": len(records),
        "level_counts": level_counts,
        "duplicates": duplicates,
        "output_json_path": str(output_json_path),
        "db_path": str(db_path) if db_path else None,
        "profile_id": profile_id,
        "seeded_count": seeded_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Niklas's Grade 1 spelling words from CSV.")
    parser.add_argument("csv_path", type=Path, help="Path to exported Niklas spelling words CSV.")
    parser.add_argument(
        "--output-json",
        type=Path,
        default=DEFAULT_OUTPUT_JSON,
        help="Destination path for spelling-words.json",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to SQLite database to refresh",
    )
    parser.add_argument(
        "--no-db",
        action="store_true",
        help="Only write spelling-words.json without updating SQLite",
    )
    parser.add_argument(
        "--profile-id",
        default=DEFAULT_PROFILE_ID,
        help="Target child profile_id (default: niklas)",
    )
    args = parser.parse_args()

    summary = seed_niklas_from_csv(
        args.csv_path,
        output_json_path=args.output_json,
        db_path=None if args.no_db else args.db_path,
        profile_id=args.profile_id,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
