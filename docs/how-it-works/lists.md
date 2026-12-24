# Lists by voice

This page tells which lists the voice sees, how it reads them, finds items and changes them, and what it logs.

Status: v0.5.2 (branch `feat/voice-lists`). Last change: 24/12/2026.
Code: `voice_gateway/lists.py`, `voice_gateway/lists_client.py`, `voice_gateway/bot.py`.
Spec: `docs/superpowers/specs/2026-12-22-voice-lists-design.md`.

## Names

| Name | Meaning |
|---|---|
| List | A to-do list of Home Assistant from the integration `local_todo` or `shopping_list`. |
| Default list | The list of the integration `shopping_list`. |
| Item | One line of a list. |
| Open item | An item that is not completed. |
| Completed item | An item that is checked off. The app can bring it back. |
| Candidate | An open item that fits only a part of what the person said, together with other items. |
| Part | The group of 5 items, at most, that one read gives. |

## 1. Which lists

**Done.** The voice reads, adds, completes, moves and creates on all lists, on the satellites and on the voice web page.

- Alexa lists come from another integration, so they stay out. All people in the house use the same lists.
- The voice gateway reads the list names when a conversation starts. It puts them in the description of the read tool.
- If that read fails or takes more than 1 s, the conversation starts without the names. The tools still work.
- Each request reads the lists again. A new list needs no setting.
- The new tools replace the four Home Assistant list tools in the voice. The brain and taught routines keep the old ones.

A list name matches without case, accents, plural endings, articles, "lista", "minha", "nossa" or "meu".

- An equal name wins. Without one, a part of a name is sufficient when only one list has it.
- If more than one list fits, nothing changes. She gets the names that fit.
- If no list fits, nothing changes. She gets the names that exist.
- With no name ("minha lista"), she uses the default list.
- "Compras" also means the default list while its name is "Shopping list".

## 2. Reading in parts of 5

**Done.** One read gives 5 open items at most, with the total and the number that remain. The limit is in the code (owner, 22/12).

- The order is the order of the list in Home Assistant.
- A request for more gives open items that this conversation did not read yet.
  Reason: a position would skip one item after a check off.
- A request without "more" starts from the beginning.

## 3. How an item is found

**Done.** The comparison ignores case, accents, articles and plural endings.

1. An open item with an equal text wins.
2. Without one, she takes the open items that contain all the words the person said.
3. If one item fits, she changes it.
4. If more than one fits, she changes nothing for it. She gets 5 candidates at most, and their total.
5. If none fits, the result says that the item was not found.

- Each item of a request has its own result. The clear ones are done, and the others are reported.
- A text that the person says twice in one request counts once, also in an add and in a new list.
- A new item gets a capital first letter only if its whole first word is in lower case. Reason: "iPhone" stays.

## 4. What each change does

**Done.**

| Request | What happens |
|---|---|
| Add | An open item with the same text is not added twice. A completed item with the same text opens again. |
| Check off, remove | Both complete the item. Nothing is deleted. |
| Clear a list | All open items are completed. The list stays. |
| Move | She writes in the destination first, then deletes from the origin. |
| Create a list | If a list with that name exists, she does not create it again. New items go into that list. |

- An item has 200 characters at most. A list name has 40 characters at most.
- To delete a whole list, use the Home Assistant app.
- If Home Assistant refuses the delete of a move, the item stays in both lists. The result says so.
- If the delete of a move gets no answer, the item is "not known". Home Assistant can have deleted it.
- A move carries only the text of the item. It does not carry a due date or a description.
- Each result comes from the answer of Home Assistant. A refusal gives "not changed". No answer gives "not known".
- After the first write with no answer, she writes nothing more in that request. The other items stay "not changed".
- One request has 20 s. After that time she starts no change and no new list. The rest is "not changed".
  Reason: the voice tool stops after 30 s, and then the person gets no true result.
  The wait for an earlier request counts in the 20 s.
- If the 20 s end between the two writes of a move, that item is in both lists. The result says so.
- A read that waits more than 20 s for an earlier request says that she cannot read the lists.
- When a result is "not known", it gives no count of open items.
- A result names 5 failed items at most, and gives their total.
- An interruption of her speech does not cancel a change. It can cancel a read.

## 5. Logs

**Done.** The log of the voice gateway holds these lines. The two lines hold no item text and no list name.

| Log line | What it holds |
|---|---|
| `[<session>] <tool> -> ok=…` | The result of one request: the number of items in each group, and the reason when the whole request failed. |
| `listas da casa: nenhum nome lido…` | A conversation started without the list names. |

## 6. Open items

1. **Live test.** **Planned.** The owner tests on both satellites before the release goes to stable.
   The creation of a list by voice was not tested on the real Home Assistant.
2. **Taught routines.** A routine taught by demonstration does not learn the new tools.
3. **Stop using the lists of the Echo.** **Planned** (spec 22/12). The house steps are done (checked 24/12).
   The default list has its new name. The open items of the Alexa lists are in the lists with the same name.
   One Alexa list has no such list, so its items were not copied.
