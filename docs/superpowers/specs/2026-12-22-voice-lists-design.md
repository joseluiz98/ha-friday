# Lists by voice

Date: 2026-12-22. Size: project (voice gateway, one house step). Status: approach B chosen by the owner on 22/12; design approved by the owner on 22/12. Changes made while the plan was written are marked "(plan, 22/12)".

## Intent

The owner wants to stop using Alexa for lists and use F.R.I.D.A.Y. instead, with the lists of Home Assistant and the smallest delay.
Today the voice sees one list only, reads all of its items at once, needs the exact text to complete or remove an item, and cannot create a list or move an item.

## Goals

1. Read, add, complete, move and create, on any Home Assistant list, by voice, with no help from the brain.
2. A long list is heard in parts of 5. She offers the rest in her own words.
3. A list made in the app or by voice works in the next conversation, with no setting to change.

## Non-goals

- Alexa lists: not read, not synchronised.
- Due dates, descriptions and reminders for an item.
- Private lists. All people in the house use the same lists.
- Deleting a whole list by voice. This is done in the Home Assistant app.

## Anti-goals

- She says that she changed an item, and the list did not change.
- She changes the wrong item because two items look alike.
- An item is lost in a move.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| A | Expose the lists to the voice and keep the four Home Assistant tools | Ready in minutes. No parts of 5, no create, no move, exact text only |
| **B (owner, 22/12)** | Own tools in the voice gateway, in place of those four | Does everything, tested in the repo, arrives by OTA. More work |
| C | Home Assistant scripts | No release. Creating a list is awkward, and it adds tools beside the four |

## Design

### Which lists

All lists of the integrations `local_todo` and `shopping_list`. Alexa lists come from another integration, so they stay out.
The gateway reads the names when a conversation starts and puts them in the tool descriptions. A failure there does not delay or stop the conversation.
A list name matches without case, accents or the words "lista", "de", "da", "do". No match changes nothing and returns the names that exist.
With no name ("minha lista"), the shopping list is used, as on Alexa (plan, 22/12). It also answers to "compras" while its name is still "Shopping list".

### The five tools

They replace `todo__get_items`, `todo__HassListAddItem`, `todo__HassListCompleteItem` and `todo__HassListRemoveItem`, which the gateway filters out of the tools the voice sees. The brain and other clients keep them. Taught routines also keep them, so no routine breaks (plan, 22/12).

| Tool | Parameters | Result |
|---|---|---|
| `read_list` | `list`, `more` | Up to 5 open items, `total` and `remaining` |
| `add_to_list` | `list`, `items` | What was added, and what was already there |
| `check_off_list_items` | `list`, `items` or `all` | What was completed, not found or ambiguous, and how many stay open |
| `move_list_items` | `from_list`, `to_list`, `items` or `all` | The same, for the move |
| `create_list` | `name`, `items` (optional) | The new list, or the fact that it already exists |

### Reading in parts of 5

- The tool never returns more than 5 items. The limit is in the code, not in an instruction.
- The result states facts: how many items the list has, which ones these are, and how many remain. The words of the offer are hers. No ready phrase is given.
- `more` brings the open items that this conversation did not read yet, not "from position 6" (plan, 22/12). Reason: if an item is checked off between two parts, a position would skip one item.
- With 6 items she reads 5, and 1 remains. This is the case the owner described ("mais 1 item").
- If the person asks for all items at once, she can call the tool again without a question.
- The order is the order of the list in Home Assistant.

### Finding an item

1. Compare without case, accents, articles and the final "s" of a plural. An equal text wins.
2. Without an equal text, use the open items that contain all the words the person said.
3. One result: act. More than one: change nothing for that item and return the candidates (5 at most, with the total). None: say so.

In a request with several items, each item has its own result. The clear ones are done, and the others are reported.
There are no ids. The full text of a candidate is an equal text in the next call. If two open items have the same text, the first one is used.

### Rules for changes

- **Complete and remove are one action.** "Risca o café" and "tira o café" complete the item. She does not read it again, and the app can bring it back.
- **"Limpa a lista"** completes all open items (`all`). It does not delete them.
- **Add:** an open item with the same text is not added twice. A completed item with the same text is opened again.
- **Move:** write in the destination first, then delete from the origin. If the delete fails, the item stays in both lists and the result says so.
- **Every result comes from Home Assistant's answer.** An error or a timeout is reported as "not changed" or "not known", never as done.
- A write is not cancelled when the person interrupts her.

### Files

- New `voice_gateway/lists.py`: names, matching, parts of 5 and the texts the model reads, with no network.
- New `voice_gateway/lists_client.py`: the Home Assistant calls.
- `voice_gateway/bot.py`: declares and registers the tools and filters the four old ones.
- New page `docs/how-it-works/lists.md`, in the same PR.

## Facts checked on 22/12

- From the gateway container: finding the lists takes 5 to 12 ms and reading one takes 8 ms.
- The token of the gateway can read the configuration entries and the available flows of Home Assistant. Creating a list uses that same flow. The creation itself is not tested.
- `local_todo` and `shopping_list` both support create, update and delete of an item.
- Home Assistant 2026.12.3: the old tools compare the whole text of the item.

## Cost

One tool more than today: about 200 to 300 tokens per answer, near R$ 2 to 3 per month at the use of December (estimate, before the January prices). Fewer list requests go to the brain.

## House steps

1. After the release is installed: rename "Shopping list" to "Compras".
2. Copy once the open items of the Alexa lists to Home Assistant: shopping, automation ideas, electronics, storage room and car. Create the lists that do not exist and skip items already there. The travel list is not copied. The Alexa lists are not deleted.
3. The owner stops using the lists of the Echo. An item said to the Echo stays at Amazon.

## Tests

- Unit tests with no network for: 0, 1, 5, 6, 10, 11 and 21 items; accents and articles; one, several and no candidate; duplicates; add again after complete; a move whose delete fails; a list that exists; an error and a timeout of Home Assistant.
- A test that the four old tools do not reach the voice, and that the texts read by the model name no internal part.
- No paid rehearsal. Live test with the owner, on both satellites:
  1. Create a list with 6 items in one request.
  2. Read it: 5 items, then an offer for 1 more. Answer yes.
  3. Complete an item by part of its name. Then use a name that fits two items: she asks which one.
  4. Move one item, clear the list, and add a completed item again.
- Promotion gate: the live test passes, and in 48 h no answer says "done" for a change that Home Assistant did not make.

## Left to the builder

- Exact Portuguese texts of descriptions and results, by the rules of the skill `designing-for-friday`.
- Timeouts, the wait for a new list to appear, and how the old tools are filtered.
