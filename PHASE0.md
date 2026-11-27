# Phase 0: the first prototype (historical record)

This file records Blazon's first prototype as it stood when it was finished. It is
kept for the measurements and difficulties it reports, and it does not describe the
current code. Since then the Xeen work moved to a live ScummVM patch
([PHASE1.md](PHASE1.md)), JSON maps became the reading layer for all four games, and
the snapshot schema and acceptance-only Speaker described below were replaced. The
Phase 0 map, fixture and equivalence test are no longer in the repository; only the
plain-Python rule in `examples/equivalent_stat_rule.py` remains. For the current
design, read [ARCHITECTURE.md](ARCHITECTURE.md).

The rest of this file is the original record, lightly edited. Present tense refers to
the prototype.

Phase 0 proves the game-independent path with a handwritten Xeen observation and no
game process. It does not prove that the shared map layer is worth retaining.

## What exists

- A JSON map whose `structure` and `voice` sections are siblings.

- A checked-in EBNF grammar for templates and dedupe keys.

- A character-by-character tokenizer and recursive-descent parser. Templates compile
  to an AST at map load and render by tree walking.

- A deterministic reader with structure validation, structure-supplied labels,
  all-or-nothing path resolution, semantic dedupe, explicit-repeat bypass, and traces.

- A Unix-socket speaker using one JSON message per line and mandatory capability
  negotiation.

- A delivery controller implementing ScummVM's five actions: `interrupt`,
  `interrupt_no_repeat`, `queue`, `queue_no_repeat`, and `drop`.

- A speech-dispatcher backend and a log backend. Choose the other backend with one
  command-line value; neither change reaches the reader.

- A handwritten twenty-cell character-information fixture and an end-to-end driver.

No ScummVM file, C++ file, or game data was changed.

## Demonstration

The prototype's demonstration ran with `python3 -m blazon.demo`. That command now
runs the Phase 1 demonstration instead. The Phase 0 log backend produced:

~~~text
map: world-of-xeen.en.phase0@0.0.1
fixture: 20 Xeen character fields; focus=cursor cell 0, Might
speaker: negotiated interrupt, interrupt_no_repeat, queue, queue_no_repeat, drop
standard: 'Might 18'; speaker accepted=True
standard trace: {"map": "world-of-xeen.en.phase0@0.0.1", "observation": "fixture-character-focus-might-1", "structure": "xeen.character-info", "voice_rule": "character.focus.stat"}
detailed: 'Might 18; base 16; +2 from equipment'; speaker accepted=True
detailed trace: {"map": "world-of-xeen.en.phase0@0.0.1", "observation": "fixture-character-focus-might-1", "structure": "xeen.character-info", "voice_rule": "character.focus.stat"}
explicit repeat: 'Might 18'; speaker accepted=True
explicit repeat trace: {"map": "world-of-xeen.en.phase0@0.0.1", "observation": "fixture-character-focus-might-1", "structure": "xeen.character-info", "voice_rule": "character.focus.stat"}
same observation twice: spoken=False; trace={"dedupe_suppressed": true, "map": "world-of-xeen.en.phase0@0.0.1", "observation": "fixture-character-focus-might-1", "structure": "xeen.character-info", "voice_rule": "character.focus.stat"}
missing optional field: spoken=False; trace={"map": "world-of-xeen.en.phase0@0.0.1", "observation": "fixture-character-missing-description-2", "structure": "xeen.character-info", "unresolved_reference": "focus.description", "voice_rule": "character.focus.stat.optional-description"}
malformed template: load failed: <deliberately-malformed-map>: voice.rules[1].render.standard: expected an identifier after '.' at line 1, column 14; offending token '.'
speaker log:
  navigation: Might 18
  navigation: Might 18; base 16; +2 from equipment
  navigation: Might 18
~~~

The malformed position is local to the template. The error also names the map source,
rule number, render preset, and offending token, so the author can locate the physical
JSON field without a second runtime failure.

## Fixture fidelity

The fixture follows the hook that Phase 1 later used: the redraw in
`CharacterInfo::execute()` immediately before `loadCharacterDetails()`.

- It has all twenty cursor cells in `expandStat()` semantic order.

- Character identity is roster id 7 with session lifetime.

- Every field key is a Source constant and declares screen-instance lifetime.

- The screen instance is `xeen.character-info/1` with monotonic counter 1.

- Focus is game-authoritative cursor cell 0 and names the Might node.

- The sixteen `STAT_NAMES` fields and separately exposed party-gold label remain
  Source labels.

- Party gems, food, and condition deliberately have no Source label. Their overview
  labels are recorded as embedded in `CHARACTER_DETAILS`, and Structure supplies
  English labels.

- Might keeps effective value 18, base 16, and equipment modifier +2 in one field.

The numeric values are a controlled handwritten state, not a claim that a particular
save file contains them. The field inventory, identity grades, label availability,
focus, and extraction point are the transcribed facts.

## Does the map rule beat code?

The answer is split.

The individual voice rule does beat the direct Python equivalent. The normal map rule
is 22 physical JSON lines, including provenance. The deliberately straightforward
equivalent in `examples/equivalent_stat_rule.py` is 72 physical lines and 62
nonblank lines. The comparison describes the Phase 0 prototype, whose map has
since been replaced. The test at the time verified byte-identical text, delivery,
category and dedupe key for the detailed fixture. In the map, the three wordings, match,
delivery, category, dedupe key, and provenance are visible together. In Python, the
same facts are mixed with focus lookup, branches, state, and trace construction.

That does not yet show that the shared layer pays for itself. The one 22-line rule
depends on roughly 800 lines of parser, loader, and reader code, plus the Speaker. The
map is 222 lines because twenty nearly identical structure declarations each repeat
provenance. One rule cannot amortize that machinery.

For twenty screens and two games, voice rules are worth maintaining as map data only
if the next several real screens continue to fit nested equality conditions and named
paths. That would let the parser cost amortize and keep wording changes out of
Python. Phase 0 supplies no real second rule or Source evidence, so the
evidence-backed decision today is: keep the prototype, but do not promote the shared
map layer or schema. Direct per-game Python remains the safer default until the next
screens show repeated savings.

The Speaker is a different result. Its socket and backend boundary already isolate
speech-dispatcher and provide testable delivery semantics. That portion is worth
sharing independently of whether maps survive.

## What fought back

- Provenance dominates Structure. Twenty declarations repeat almost the same evidence
  record. JSON has no native reuse, and a provenance-reference mechanism would itself
  add language. This was the largest source of ceremony.

- Label ownership needs an explicit rule. When Xeen cannot expose an overview label,
  Structure supplies it during normalization. That works, but the observation and
  normalized view now differ, and the trace names the structure entry rather than the
  exact declaration that supplied the label.

- The detailed wording asks for an equipment modifier, while Xeen's convenient
  `getStat()` value combines several modifier sources. A real Source must extract
  the equipment contribution separately; the fixture cannot simply subtract base
  from effective value and call the difference equipment.

- A tiny template language still produced substantial parser and diagnostic code.
  Escaped braces, indices, Unicode literals, position tracking, load-time compilation,
  and unresolved-path behavior are real requirements. The parser was tractable, but
  not free.

- Five delivery actions introduce queueing and interrupt concurrency. A regression
  test was needed for the race where stopping the old utterance could accidentally
  stop its replacement. This supports the design's decision to measure whether all
  five actions remain necessary.

- The explicit repeat is a direct reader call in Phase 0 because no Commander exists.
  It proves dedupe bypass, not the final command protocol, and should not be frozen as
  that protocol.
