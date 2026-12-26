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

This fills a new datapack with the purchase approval example and opens http://127.0.0.1:8900. The deciding agents in it are plain rules for now, not a model.

## Tests

They run against a real Meko, on this computer or in Meko Cloud:

    export MEKO_TOKEN=$(meko token)
    uv run --no-project --with pytest python -m pytest -q tests
