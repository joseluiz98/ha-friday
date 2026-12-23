# Something new

This page tells how the short playful text of the good morning is written, checked, told and never repeated.

Status: after v0.5.1 (branch `feat/something-new`). Last change: 22/12/2026.
Code: `server/cataloger/something_new.py`, `voice_gateway/something_new.py`, `voice_gateway/bot.py`.
Spec: `docs/superpowers/specs/2026-12-22-something-new-design.md`.

## Names

| Name | Meaning |
|---|---|
| Item | One text of about 40 words, with one theme. |
| Stock | The items that are ready. The file is `/srv/friday/state/something-new/stock.json`. |
| Dated item | An item that names a day or a date. It is good only for its day. |
| Free item | An item with no date. It is good for any day. |
| Writer | The model that picks the theme and writes the text: `gemini-3.1-pro-preview`. |
| Checker | The model that compares the facts with Wikipedia: `gemini-3.8-flash`. |

## 1. Writing at night

**Done.** Each night at 00:50, the VM writes items until the stock has one item made for the day and two more.

- The theme is free. The date is a possible theme, not an obligation (owner, 22/12).
- The writer gets the last 60 themes and the last 5 texts. It must not use them again.
- If the writer does not answer, or gives no text, `gemini-3.8-flash` writes that night.
- With 5 free items that nobody heard, no item for the day is written. Reason: cost.
- One night writes 8 texts at most. This limit was chosen, not measured.
- If Google or Wikipedia does not answer, the night stops. The stock of the day before stays.

## 2. The checks

**Done.** A text goes into the stock only if it passes all the checks.

1. The code checks the length (20 to 70 words), and refuses links, emoji and markup.
2. The code refuses a theme or an article of the last 180 items.
3. The code refuses a question at the end if the item written before it also ends with one.
4. The VM reads the Wikipedia article of each fact, in Portuguese and in English.
5. The checker lists each fact of the text, with the sentence that proves it.
6. The code looks for that sentence in the article. If it is not there, the text is refused.
7. Each fact that the writer declared, and each number of the text in digits, needs its proof.

Reason for the checks: in the test of 22/12, 2 of 14 texts had a fact that Wikipedia did not confirm.

Limits:

- A fact that is wrong in Wikipedia passes.
- A good text is lost when Wikipedia does not have its fact.
- A number written in words needs only the proof of its fact. The code compares only digits.
- Two themes with one word in common can both pass, if their articles are different.

## 3. Telling

**Done.** The voice has the tool `tell_something_new`, on the satellites and on the voice web page.

- It answers a request for something new or for any curiosity. A question about one subject does not use it.
- A taught routine can have it as a step. `run_skill` runs it together with the Home Assistant steps.
- The dated item of today goes first. Then the item that was offered fewer times, and then the oldest one.
- One conversation gets each item one time.
- After 12:00, a text with "bom dia" goes with a note of the hour.
- With no item, she gets the fact that nothing is ready. She does not get an invented one.

## 4. No repetition

**Done.** An item is told only when her words show it, in the 1500 characters that she says after the call.

- At least 40% of its longer words must be in her speech.
- A quarter of the words that come only in its second half must also be there. Reason: a person can cut her at the start.
- Reason: a call of the tool does not prove that the person heard the text.
- After a person cuts her, what she says next does not count for the item.
- An item that she gave and did not say stays in the stock.
- An item that was given 3 times and never recognised leaves the stock. Its theme does not come back.
- These limits were chosen, not measured.
- Her text can run ahead of the sound. If a person cuts her near the end, the item can count as told.

## 5. Logs

| Line | What it holds |
|---|---|
| `refused: …` (`journalctl -u friday-something-new`) | Why a text did not pass. |
| `<day> ready=… written=… refused=…` (same place) | The result of the night. |
| `tell_something_new -> item` (container log) | The voice got an item. |
| `tell_something_new: contado […]` (container log) | The person heard the item. |

The cost goes to the ledger with the origin `something-new`, inside the part of the memory run. See [costs.md](costs.md).

## 6. Open items

1. **Her fidelity to the text is not measured.** She can add a fact that nobody checked. The first mornings show it.
2. **The writer is a preview model.** Google can remove it. Then `gemini-3.8-flash` writes each night.
