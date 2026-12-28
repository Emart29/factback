# How Factback is built

```mermaid
flowchart LR
  F[Files] -->|one fact to a line| M[(Meko memories)]
  H[Handbook] -->|sections| K[(Meko knowledge base)]
  F & H -->|every version| A[(Meko artifacts)]
  M & K -->|context_search| D[Agents decide]
  D -->|decision, reason, receipts, tokens| C[(Meko conversations)]
  D -->|what others may rely on| M
  X[Correction, new version or missing fact] --> R[Replay twice]
  C -->|which decisions saw it| R
  R -->|changes, stands or needs a person| C
  R -->|the shared fact changed too| X
  C --> S[Screen, explanation, audit report]
  C -.->|optional copy| P[(Postgres)]
```

## What each part of Meko does

| Part of Meko | Used for |
|---|---|
| Memories | Facts that agents and people share. A correction updates the memory, so its id stays and its hash changes |
| Knowledge base | The handbook. Agents find its sections in the same `context_search` as the memories |
| Artifacts | Every version of every file, named by the SHA-256 of its bytes |
| Conversations | One turn for each decision, replay, correction, ruling and message, with the reasoning and the receipts |
| Token tracking | The tokens of every model call, tied to the turn they were used for (Meko Cloud) |
| Self-learning | Repeats a search that found too little after somebody added the missing facts (Meko Cloud) |
| Datapacks | One for each desk, shared by all its agents |
| Postgres | An optional copy that finds the decisions on an old version of a fact with one query |

There is no other store. The screen, the "Explain this decision" page and the audit report are read back from the conversations each time.

## A receipt

```json
{"id": "57a263b8-…", "hash": "333f4d44…", "text": "Acme Steel: the credit limit is $9,000.", "author": "vendor-desk", "used": true}
```

Every fact a decision was shown gets one, also when the agent says it did not use it. In our tests a changed handbook section overturned an order whose agent had been shown the section and had not named it.

## Why every decision is replayed twice

A model may answer differently the second time for no reason. The first replay gets exactly the facts of the first decision. If it does not repeat the answer, nothing can be concluded, and a person decides. Only then does the second replay, with one fact changed, show what that fact did.

## What we measured

Three runs of the example on 28 December 2026, with `gpt-6-luna` and a local Meko:

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| First decisions as expected | 12 of 12 | 12 of 12 | 12 of 12 |
| Tokens for one decision, on average | 574 | 559 | 568 |
| New credit limits: tokens to check again | 22,902 | 23,454 | 23,861 |
| New credit limits: sent to a person as unclear | 1 | 0 | 1 |
| New handbook section: tokens to check again | 1,294 | 1,220 | 1,307 |
| New handbook section: the one affected order found | yes | yes | yes |

A new handbook section was cheap to check because only one order had seen it. The credit limits were not: every decision in this small example is shown six facts, so all 12 had seen the wrong one, and the correction travelled on through a second fact. In a desk with many vendors, fewer decisions would see the same fact.

The three runs cost 2 cents in all.

## Limits

- Facts come from text files with one fact to a line. A handbook needs headings that start with `##`.
- A section that is new in a handbook is not applied to earlier decisions, because none of them saw it.
- The Postgres copy was tested on PostgreSQL 16, not on the YugabyteDB database of a Meko Cloud datapack.
- Messages were tested with a receiver on the same computer, not with Slack.
