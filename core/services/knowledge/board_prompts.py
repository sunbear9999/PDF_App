"""Prompts for suggested board changes and manifest updates, merged into ``PromptManager.DEFAULT_PROMPTS``.

Both ask for short line formats instead of JSON: fewer tokens, and one bad line costs one item instead
of the whole answer. ``fill`` inserts the values once, so text from documents is never read as a template.
"""
from __future__ import annotations

import re
from typing import Mapping

BOARD_SYSTEM = """You turn a research answer into cards and links for the user's project board. The user reviews each one before it is added.

First PLAN which ideas matter and how they connect. Then write the CARDS, then the LINKS. One item per line, no other text. This example about another subject shows the layout:

PLAN
- One claim about tea and sleep, backed by a quote, with one open question.
CARDS
a1 | claim | Drinking green tea late in the day shortens deep sleep in older adults. | argument_role=thesis; stance=pro
a2 | quote | S1 | participants over sixty lost nineteen minutes of deep sleep | Gives the size of the effect
a3 | question | Does decaffeinated tea have the same effect? | status=open
LINKS
a2 | supports | a1 | measured result
a3 | blocks | a1 | the cause is not settled

Rules:
- New cards are a1, a2, a3 and so on: 3 to 9 cards. Each holds one specific idea in a full sentence that makes sense on its own.
- Evidence from PASSAGES must be a quote card: the passage label, then words copied exactly, then why they matter. For a long quote write its first words … its last words.
- Choose the most exact card type. Add a field only when you know its value. Use only the listed types, fields and values.
- Link every new card. A link reads left to right: the first card supports, answers or contradicts the second."""

BOARD_EDIT_RULE = """- When the answer sharpens or corrects a card in YOUR CARDS, change that card instead of adding a similar one: n1 | edit | text=the improved full sentence. Fields can change too: n1 | edit | status=answered. On a quote card change only its note: n2 | edit | note=why it matters.
- Never repeat a card that is already on the board. Link to it by its id instead, for example: a2 | supports | n1 | reason"""

BOARD_QUERY = """{type_guide}
{cards}{others}{passages}
USER ASKED: {question}

ANSWER TO TURN INTO CARDS:
{answer}

Write PLAN, CARDS and LINKS now.{reminder}"""

MANIFEST_SYSTEM = """You keep a short record of what one research project is about: its thesis, goals, topics, decisions and open questions. You read the latest exchange and write only what should change in the record.

Record only the project's own subject: the specific things, people, places, events, causes and claims the user is studying, and the questions the user is asking about them.
Never record advice on how to research or write: ordering evidence, checking sources or bias, handling counterarguments, defining terms, choosing a method, next steps. The answer may be full of such advice; skip it, and keep only the subject it talks about.

Write one change per line and nothing else. Example lines from a project about tea and sleep:
SET Core Thesis = Drinking green tea late in the day shortens deep sleep in older adults.
ADD Goals = Find out how much deep sleep one evening cup costs.
ADD Major Topics = Caffeine and deep sleep: dose; time of day
ADD Open Questions = Does decaffeinated tea have the same effect?
REMOVE Open Questions = Is tea popular?

Rules:
- The sections are Core Thesis, Goals, Major Topics, Decisions and Open Questions.
- Major Topics are short names of subjects, not tasks. Open Questions are real questions about the subject and end with a question mark. Decisions are choices the user stated.
- Keep every line under 25 words, without brackets or labels such as n4 or M3.
- Skip anything the record already says. REMOVE an entry, copied exactly, only if the exchange answers or replaces it.
- Write at most 6 lines. If nothing about the subject is new, write only: NONE"""

MANIFEST_QUERY = """PROJECT RECORD NOW:
{notes}

{overview}

USER ASKED:
{question}

ANSWER:
{answer}

Write the changes to the project record now: only the subject being studied, no research or writing advice."""

EXAMPLE_TEXTS = {"drinking green tea late in the day shortens deep sleep in older adults.",
                 "participants over sixty lost nineteen minutes of deep sleep", "does decaffeinated tea have the same effect?",
                 "find out how much deep sleep one evening cup costs.", "caffeine and deep sleep: dose; time of day"}
BOARD_REMINDER = " Improve {ids} with edit lines where the answer is more exact, and quote the passages."
SYSTEM_KEYS = ["Board Changes System", "Board Changes Edit Rule", "Board Changes Reminder",
               "Manifest Changes System"]
QUERY_KEYS = ["Board Changes Query", "Manifest Changes Query"]
PROMPTS = {
    "Board Changes System": BOARD_SYSTEM, "Board Changes Edit Rule": BOARD_EDIT_RULE, "Board Changes Query": BOARD_QUERY,
    "Board Changes Reminder": BOARD_REMINDER,
    "Manifest Changes System": MANIFEST_SYSTEM, "Manifest Changes Query": MANIFEST_QUERY,
}


def fill(template: str, values: Mapping[str, str]) -> str:
    text = re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
