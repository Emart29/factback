# Factback

When a fact that several agents share proves wrong, Factback finds every decision that saw it, replays each one with only that fact corrected, and tells the people whose answer changes.

Entry for ContextCon, theme 7 "Show Your Work". In development.

## How it works

- A shared fact is a Meko memory. A decision is a saved Meko conversation turn.
- Each decision keeps a receipt for every fact it was shown: the memory's id, the hash of its text, and whether the agent said it used it.
- A recall corrects the memory, then replays each decision that saw the wrong version, twice: once unchanged as a control, once with the fact corrected.
- The result is `changes`, `stands`, or `needs a person` when the unchanged replay does not repeat the first answer.

- When a decision that changes had shared a fact of its own, that fact is recalled too, so a correction follows the chain.

## Try it

    export MEKO_TOKEN=$(meko token)
    python -m factback

This fills a new datapack with the purchase approval example and serves the screen at http://127.0.0.1:8900. The deciding agents follow plain rules, so no model is needed.

To run them with an OpenAI model instead, which takes about 25 seconds to fill the example:

    export OPENAI_API_KEY=...
    python -m factback --agents model

Three runs with `gpt-6-luna` made all 36 decisions as expected. After the correction, 35 of 36 were as expected and one went to a person, because its unchanged replay did not repeat the first answer. The three runs cost 2 cents together. Factback stops calling the model at $1; set `FACTBACK_BUDGET` to change that.

## Tests

They run against a real Meko, on this computer or in Meko Cloud:

    export MEKO_TOKEN=$(meko token)
    uv run --no-project --with pytest python -m pytest -q tests
