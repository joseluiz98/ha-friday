# Model costs (LLMs and Voice Models)

This page tells where the cost figures come from, how the report divides them, and what Home Assistant shows.

Status: after v0.5.2 (branches `fix/cost-split-from-invoice` and `feat/anthropic-cost`).
The "Model cost" names are in branch `feat/english-names`. It is not in a release. Last change: 27/12/2026.
Code: `server/cost/official.py`, `server/cost/official_anthropic.py`, `server/cost/cost_report.py`, `server/cost/pricing.py`, `agents/server/friday_server_agent/cost.py`.
Spec: house document `2026-10-23-gemini-cost-instrumentation-design.md` (not in this repository).

## Names

| Name | Meaning |
|---|---|
| Invoice | The billing data that Google exports to BigQuery: cost in BRL for each day and each item. |
| Claude cost | The cost in USD that Anthropic gives through its cost API (beta) for each day and model. It is before credits and before tax. |
| Admin key | The key that can read the Claude cost. It is not the key that calls the model. |
| Usage records | Our own list of model calls, with tokens and no cost. Each call has a source: `voice`, `brain` or `lucid`. The night text of the good morning is inside `lucid`. |
| Closed day | A day 3 or more days before today, with its invoice. Google can still correct a newer day. |
| Open day | Today, the two days before it, and any day with no invoice. |
| Others (`outros`) | The part of the invoice with no usage record: embeddings, generated speech and other models. Before 24/10/2026 it also holds the voice. |

## 1. Where a cost comes from

**Done** (owner, 22/12).

1. At 07:00 each day, the VM reads the last 40 days of the invoice.
2. For a closed day, the total is the invoice. Each model gets its own part of the invoice.
3. If two sources use the same model, their usage records divide that part. The brain and Lucid Dreaming do this.
4. For an open day, the cost is an estimate: the usage records at list price, times a ratio.
   The ratio is the invoice divided by the usage records, for that model, on its last 5 closed days.

- Reason for the ratio: Google reports more voice text to us than it bills.
  Measured (December 2026): about 27% more until 16/12, and about two to three times the billed text from 17/12.
- A model with no closed day uses the BRL paid for each USD of list price. Only the invoice sets this value.
  It comes from that month, or from the last of the 6 months before it. December 2026: R$ 6.52. With no such month, it is 7.4.
- If the code does not know the text of an invoice item, its cost goes to Others. The total stays right.

## 2. Claude

**Done in the code. Not active in the house.** The brain uses Gemini, and there is no Admin key yet.

1. The usage records of the brain include each Claude call. A cache write has its own price, so it has its own count.
2. At 07:00 each day, the VM reads the Claude cost of the last 40 days. It needs the Admin key.
3. The report adds the Claude cost to the closed days of the Google invoice, and to the same totals.

- **BRL for each USD of Claude: 5.87.** Reason: Anthropic charges a card in USD.
  The value is the rate of 22/12/2026 plus 3.5% IOF. It does not follow the exchange rate.
- Claude Haiku 5.5 costs five times more when the prompt of one call has more than 100,000 tokens.
  The report uses the higher price for that call ([Anthropic](https://platform.claude.com/docs/en/about-claude/pricing)).
- If Anthropic gives no cost for a closed day with Claude calls, the report uses the list price. It says so.
  Reason: a missing key must not make Claude look free.
- Anthropic can take up to 24 hours to give the cost. The VM keeps only complete days.

To start it:

1. In the Claude Console, set up an organization. An individual account cannot make an Admin key.
2. Make the Admin key in the same organization as the key of the brain.
3. Put it in `/srv/friday/state/cost/anthropic-admin-key` on the VM, with owner root and mode 600.

Limits:

- The Admin key can also manage the organization. Give it an expiration date.
- The cost API was not used with a real key. The tests use answers with the documented format.

## 3. What you can see

**Done.**

| Place | What it shows |
|---|---|
| Report `month`, `day` | The total, and the parts by source, by request type and by model. The parts add up to the total. |
| Report `projection` | Next month, from the last 30 days, at the prices of next month. Others stays at its past cost. |
| Home Assistant | Cost of today with its parts, cost of the month, projection for this month, and the budget alert |

- The projection counts days for each source, not for each model. A model that replaces another is not extra use.

Limits:

- The cost of today is always an estimate.
- In Home Assistant, only the cost of today has parts. The parts of the month are in the report.

## 4. Open items

1. **The ratio follows a change with a delay.** If Google changes how it reports tokens, open days are wrong for some days.
   The closed days stay right.
