# Factback

When a fact that several agents share proves wrong, Factback finds every decision that saw it, replays each one with only that fact corrected, and tells the people whose answer changes.

Entry for ContextCon, theme 7 "Show Your Work". [Try it live](https://factback-production.up.railway.app), no login needed. [Watch the demo](https://youtu.be/eK_o0PrzcgQ) (3:43). [How it is built and what we measured](docs/architecture.md).

## How it works

- A shared fact is a Meko memory. A decision is a saved Meko conversation turn.
- Each decision keeps a receipt for every fact it was shown: the memory's id, the hash of its text, and whether the agent said it used it.
- A recall corrects the memory, then replays each decision that saw the wrong version, twice: once unchanged as a control, once with the fact corrected.
- The result is `changes`, `stands`, or `needs a person` when the unchanged replay does not repeat the first answer.
- When a decision that changes had shared a fact of its own, that fact is recalled too, so a correction follows the chain.
- A person settles an unclear case on the screen, with a reason and their name. Later corrections are checked against that decision too, but only a person can change it.
- "Explain this decision" tells one decision as a short story for a reader who is not technical. It is put together from the saved records, and no model writes it.

## Files the facts came from

Facts often come from a file, and a new version of it can make several of them wrong at once. Factback keeps each version in Meko as an artifact, which Meko names by the SHA-256 of its bytes, and each fact remembers the file and the line it came from.

Open the file on the screen and give it the new version. Factback lists the facts whose line is gone, how many decisions saw each one, and the closest new line as a suggested correction. Nothing changes until you press the button. A fact that the new version does not mention at all stays on a list to check, on the screen and in the audit report.

This works on text files, one fact to a line.

## The handbook that agents search

A longer file, such as the purchase handbook in the example, also goes into Meko's knowledge base. Agents find its sections with the same search as the shared facts, and a section that a decision was shown gets a receipt too. File a new version and Factback replays the decisions that saw a section it changed. Text that is only in an older version is never used.

## When an agent was missing something

A decision can also be wrong because nobody told the agent. Press "It was missing something" on the decision and type the facts. Factback shares them, replays the decision with only those added, and follows the chain. On Meko Cloud it then asks Meko's self-learning to repeat the search that found too little, and shows how well it is answered now.

"New order" asks the agents to decide a case of your own. A vendor that nobody has checked is checked first.

## Telling people

After a correction, the screen lists who has to be told and the exact message. A person is told when what stands now differs from what they were last told, so nobody hears twice about one change. Nothing is sent until someone presses the button.

Give Factback an address for each person to send the messages, for example a Slack incoming webhook. It posts JSON with a `text` field.

    python -m factback --people people.json

    {"Ngozi (stores)": "https://hooks.slack.com/services/..."}

The addresses are secrets: keep the file out of git. For a person without an address, tell them yourself and press "I told them". Meko records who was told what, when and how.

## Postgres

Meko holds every record. Factback can also keep a copy of the decisions and receipts in Postgres, so that a recall finds the affected decisions with one query and does not read every conversation:

    uv run --no-project --with 'psycopg[binary]' python -m factback --db postgresql://...

`FACTBACK_DB` does the same. The copy is rebuilt from Meko at each start, so it can be dropped at any time. It has been tested on PostgreSQL 16, not yet on the YugabyteDB database of a Meko Cloud datapack.

## Try it

    export MEKO_TOKEN=$(meko token)
    python -m factback

This fills a new datapack with the purchase approval example, three source files included, and serves the screen at http://127.0.0.1:8900. The deciding agents follow plain rules, so no model is needed.

To run them with an OpenAI model instead, which takes about 25 seconds to fill the example:

    export OPENAI_API_KEY=...
    python -m factback --agents model

Three runs with `gpt-6-luna` made all 36 decisions as expected. After the correction of the credit limits, 34 of 36 were as expected and two went to a person, because their unchanged replay did not repeat the first answer. The three runs, with a new handbook and a new order each, cost 2 cents together. The tokens of each decision are kept with it, and Meko Cloud counts them too. Factback stops calling the model at $1; set `FACTBACK_BUDGET` to change that.

### On Meko Cloud

Make a key under Settings, API Keys, then:

    export MEKO_URL=https://mcp.mekodata.ai/mcp
    export MEKO_TOKEN=mko_tkn_...

The example was run there on 27 December 2026: all 12 decisions came out as they do on a local Meko, and one new version of a file changed the same 4. Filling the example takes about 40 seconds and 21 searches. The handbook, the missing facts and the self-learning check were tried there on 28 December in a smaller datapack: after two facts were added, Meko rated the repeated search "high", up from "mid". The free plan allows 10 datapacks in all, deleted ones included. Three things differ from a local Meko, and Factback handles each:

- A saved turn can be read only about 6 seconds later. Until then Factback counts it from its own memory, so a recall cannot miss a decision that was just made.
- Meko Cloud writes memories of its own from the conversations. Nobody shared those, and one can repeat a fact after it was corrected, so no decision may rest on them. The audit report counts them.
- A session id is shared by all datapacks of an account, so Factback puts the datapack's id into it.

## The public demo

`python -m factback.public` serves the example to visitors. Each one works in a datapack of their own, which is deleted after an hour without use. The `Dockerfile` runs it with a Meko beside it, so it needs no key. Set `FACTBACK_HOSTS` to the name of the site; on Railway it is found by itself.

## Tests

They run against a real Meko, on this computer or in Meko Cloud:

    export MEKO_TOKEN=$(meko token)
    uv run --no-project --with pytest --with 'psycopg[binary]' python -m pytest -q tests

With `FACTBACK_DB` set, every test of the core runs twice, with and without Postgres.

## Licence

Apache 2.0. See `LICENSE`.
