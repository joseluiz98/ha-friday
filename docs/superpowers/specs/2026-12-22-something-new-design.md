# Something new for the good morning: design

Owner decisions of 22/12/2026. Research: the owner read 41 real texts of the "Tell me something new" action of Alexa.

## Why

The taught "good morning" routine promised a curiosity in its description, but no step gave one. She left it out in all 11 runs of December.
The owner wants the idea of the Alexa action: a themed, playful text that the model creates. He does not want a fixed "on this day" tool.

## Goals

- One new text each day, with a free theme, about 40 words, in the tone that the owner approved in a blind test.
- No false fact and no repeated theme.
- It works as a step of a taught routine and as a request at any time.

Not in scope: news, a theme on request, a text for one person, a new setting or entity in Home Assistant.

## Approaches

| Way | Result |
|---|---|
| The voice model invents it at the moment | Simple. She does not know what she told yesterday, and nobody checks the facts. |
| A text model writes and checks it at night (chosen) | The facts are checked, the themes do not come back, and the morning has no delay. |
| A list of facts of the day | Rejected by the owner: "ferramenta engessada". |

## Decisions

1. Writer: `gemini-3.1-pro-preview` (owner's blind test, 5 to 2). `gemini-3.8-flash` writes when it does not answer.
2. Check: `gemini-3.8-flash` compares each fact with Wikipedia in Portuguese and in English. The code then looks for the quoted proof in the article.
   Reason: 2 of the 14 test texts had a fact that Wikipedia did not confirm.
3. The night leaves one text for the day and two more. A text with a date is lost after its day.
4. The taught rule "greet with a daily curiosity" left the rules file on 22/12 (owner). The routine step replaces it.
5. An item is told only when her own words show it. The voice gateway compares what she said with the text.
6. Two texts in a row never end with a question. Reason: the writer ended 6 of 7 test texts with an offer.
7. No new setting and no new entity.

## Parts

- `server/cataloger/something_new.py`: writes the stock, `stock.json`. It is the only writer of that file.
- `voice_gateway/something_new.py`: the tool `tell_something_new`. It only adds lines to `events.ndjson`.
- `run_skill`: runs the tool as a step of a routine.
