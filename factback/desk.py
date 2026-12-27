"""Decisions that keep a receipt for every shared fact they saw, and the recall of a fact that proves wrong.

Everything is stored in Meko: a fact is a memory, a decision is a saved conversation turn, and the receipt is in the
turn's metadata. A receipt holds the memory's id and the hash of its text, so it names one version of one fact.
"""
import concurrent.futures
import dataclasses
import json
import uuid
from typing import Any, Callable

from factback.meko import Meko

KIND = "factback/decision"
FACT = "factback/fact"
NOTICE = "factback/notice"
RECALL = "factback/recall"
RULING = "factback/ruling"
TOLD = "factback/told"
DOCUMENT = "factback/document"
MAX_DEPTH = 10  # how far a correction may travel through facts that decisions shared


@dataclasses.dataclass
class Fact:
  id: str
  hash: str
  text: str
  author: str

  @classmethod
  def read(cls, row: dict[str, Any]) -> "Fact":
    return cls(row["id"], row["hash"], row["memory"], row.get("agent_id") or "")


@dataclasses.dataclass
class Verdict:
  outcome: str  # what is compared when a decision is replayed
  reason: str
  used: list[str]  # ids of the facts that the decider says it relied on
  shares: str = ""  # a fact that other agents may rely on because of this decision


Decider = Callable[[dict[str, Any], list[Fact]], Verdict]


class Desk:
  """One shared datapack, the agents that decide with it, and the recall."""

  def __init__(self, meko: Meko, datapack: str, home: str):
    self.meko, self.datapack = meko, datapack
    self.home = home  # the conversation that setup and recall calls are logged under
    self.index = None

  @classmethod
  def create(cls, meko: Meko, name: str) -> "Desk":
    boot = meko.call("conversation_create", agent_id="recall", session_id=f"setup-{uuid.uuid4()}", title=f"{name}: setup")
    pack = meko.call("datapack_create", name=name, conversation_id=boot["id"])["datapack_id"]
    home = meko.call("conversation_create", agent_id="recall", session_id="recall", title="Recall", datapack_id=pack)
    return cls(meko, pack, home["id"])

  @classmethod
  def open(cls, meko: Meko, datapack: str) -> "Desk":
    """Opens a datapack that `create` made. Meko returns the same conversation for the same session id."""
    home = meko.call("conversation_create", agent_id="recall", session_id="recall", title="Recall", datapack_id=datapack)
    return cls(meko, datapack, home["id"])

  def attach(self, index) -> None:
    """Keeps a copy of the decisions in Postgres, starting from what Meko holds."""
    index.rebuild(self.standing())
    self.index = index

  def learn(self, author: str, text: str, source: str = "", document: dict[str, str] | None = None) -> str:
    """An agent shares a fact. Returns the memory's id.

    `source` is the case whose decision produced the fact. `document` is the file and line it came from.
    """
    row = self.meko.call("memory_add", text=text, agent_id=author, conversation_id=self.home, datapack_id=self.datapack)
    memory = row["results"][0]["id"]
    self.save(self.home, "recall", f"{author} shared a fact", text,
              {"kind": FACT, "memory": memory, "author": author, "text": text, "source": source, "document": document})
    return memory

  def current(self, memory: str) -> Fact:
    """Reads a fact as it is in Meko now."""
    return Fact.read(self.meko.call("memory_get_by_id", memory_id=memory, agent_id="recall", conversation_id=self.home,
                                    datapack_id=self.datapack))

  def facts(self, agent: str, query: str, conversation: str, limit: int = 6) -> list[Fact]:
    found = self.meko.call("memory_search", query=query, agent_id=agent, conversation_id=conversation,
                           datapack_id=self.datapack, limit=limit)
    return [Fact.read(x) for x in found["results"]]

  def decide(self, agent: str, case: dict[str, Any], query: str, decider: Decider, tell: str) -> dict[str, Any]:
    """Makes one decision and saves it with its receipts. `tell` is the person who acts on it."""
    chat = self.meko.call("conversation_create", agent_id=agent, session_id=f"{agent}/{case['id']}",
                          title=f"{agent}: {case['id']}", datapack_id=self.datapack)["id"]
    facts = self.facts(agent, query, chat)
    verdict = decider(case, facts)
    record = {
        "kind": KIND, "case": case, "agent": agent, "tell": tell, "query": query,
        "outcome": verdict.outcome, "reason": verdict.reason,
        "receipts": [dataclasses.asdict(f) | {"used": f.id in verdict.used} for f in facts],
        # an id that was never shown is a made-up source
        "unknown": sorted(set(verdict.used) - {f.id for f in facts}),
        "shares": verdict.shares, "shared_as": self.learn(agent, verdict.shares, case["id"]) if verdict.shares else "",
    }
    self.save(chat, agent, f"Decide {case['id']}: {json.dumps(case)}", f"{verdict.outcome}. {verdict.reason}", record)
    return record

  def save(self, chat: str, agent: str, said: str, answered: str, record: dict[str, Any]) -> None:
    self.meko.call("conversation_add_message", conversation_id=chat, agent_id=agent, datapack_id=self.datapack,
                   input=said, output=answered, reasoning=record.get("reason"), metadata=record)
    stands = self.stands(record)
    if stands and self.index:
      self.index.put(chat, stands)

  @staticmethod
  def stands(record: dict[str, Any]) -> dict[str, Any] | None:
    """Returns the decision that a record leaves standing, if it says one."""
    return record if record["kind"] == KIND else record.get("decision")

  def history(self) -> list[tuple[str, str, dict[str, Any]]]:
    """Reads every record from Meko, oldest first: when it was saved, its conversation, and the record."""
    chats, found, step = [], [], 50
    while True:
      page = self.meko.call("conversation_list", datapack_id=self.datapack, conversation_id=self.home, agent_id="recall",
                            limit=step, offset=len(chats))
      rows = page.get("conversations") or page.get("results") or []
      chats += rows
      if len(rows) < step:
        break
    for chat in chats:
      offset = 0
      while True:
        full = self.meko.call("conversation_get", conversation_id=chat["id"], agent_id=chat["agent_id"],
                              include_messages=True, limit=step, offset=offset, datapack_id=self.datapack)
        rows = full.get("messages") or []
        found += [(x["created_at"], chat["id"], x["metadata"]) for x in rows
                  if str((x.get("metadata") or {}).get("kind", "")).startswith("factback/")]
        offset += len(rows)
        if len(rows) < step:
          break
    return sorted(found, key=lambda x: x[0])

  def turns(self, kind: str) -> list[tuple[str, dict[str, Any]]]:
    """Returns every record of one kind with its conversation, oldest first."""
    return [(chat, m) for _, chat, m in self.history() if m["kind"] == kind]

  def standing(self, history=None) -> list[tuple[str, dict[str, Any]]]:
    """Returns each decision as it stands now: as first made, or as the newest recall left it."""
    now = {}
    for _, chat, m in history if history is not None else self.history():
      decision = self.stands(m)
      if decision:
        now[chat, decision["case"]["id"]] = decision
    return [(chat, m) for (chat, _), m in now.items()]

  def rule(self, case: str, outcome: str, why: str, person: str, deciders: dict[str, Decider], shares: str = "") -> dict[str, Any]:
    """Records a person's decision on a case, which stands from now on, made on the facts as they are now.

    A later correction replays it like any other, but only a person can change it: if the corrected replay gives another
    answer, or the agent never agreed with the person, the case goes back to a person. `shares` is what other agents are told if the decision shared a fact.
    """
    found = [(chat, m) for chat, m in self.standing() if m["case"]["id"] == case]
    if not found:
      raise KeyError(case)
    chat, record = found[0]
    receipts = [dataclasses.asdict(self.current(x["id"])) | {"used": x["used"]} for x in record["receipts"]]
    shares = shares if record.get("shared_as") and shares else record["shares"]
    ruling = {
        "kind": RULING, "case": case, "agent": record["agent"], "tell": record["tell"], "person": person,
        "was": record["outcome"], "now": outcome, "reason": why,
        "decision": record | {"outcome": outcome, "reason": why, "receipts": receipts, "shares": shares, "person": person},
    }
    self.save(chat, record["agent"], f"{person} decides {case}", f"{outcome}. {why}", ruling)
    if record.get("shared_as") and shares != self.current(record["shared_as"]).text:
      ruling["spread"] = [self.recall(record["shared_as"], shares, f"{person} decided {case}", deciders)]
    return ruling

  def told(self, case: str, person: str, line: str, state: list[str], how: str) -> None:
    """Records that a person was told how a case stands."""
    chat, record = next((chat, m) for chat, m in self.standing() if m["case"]["id"] == case)
    self.save(chat, record["agent"], f"Tell {person} about {case} ({how})", line,
              {"kind": TOLD, "case": case, "person": person, "line": line, "state": state, "how": how})

  def recall(self, memory: str, text: str, why: str, deciders: dict[str, Decider], parent: str = "", depth: int = 0,
             document: dict[str, str] | None = None) -> dict[str, Any]:
    """Corrects a fact, then replays every decision that stands on any other version of it.

    That includes decisions left behind by a recall that was interrupted, or by an edit made in Meko itself. Calling this
    with the text the fact already has only checks for those.
    A decision is replayed twice with the facts it saw then: once unchanged, once with only this fact corrected. The
    unchanged replay is the control: a decider that does not repeat its own answer proves nothing, so a person decides.
    When a decision that changes had shared a fact of its own, that fact is recalled in the same way.
    """
    old = new = self.current(memory)
    if text != old.text:
      self.meko.call("memory_update", memory_id=memory, text=text, agent_id=old.author, conversation_id=self.home,
                     datapack_id=self.datapack)
      new = self.current(memory)
    report = {"kind": RECALL, "id": uuid.uuid4().hex[:12], "parent": parent, "memory": memory, "author": old.author,
              "was": old.text, "now": new.text, "why": why, "checked": 0, "affected": [], "document": document}
    spread = []
    cases = []
    if self.index:
      report["checked"], candidates = self.index.count(), self.index.on_other_version(memory, new.hash)
    else:
      candidates = self.standing()
      report["checked"] = len(candidates)
    for chat, record in candidates:
      seen = [x for x in record["receipts"] if x["id"] == memory and x["hash"] != new.hash]
      if not seen:
        continue
      facts = [Fact(x["id"], x["hash"], x["text"], x["author"]) for x in record["receipts"]]
      fixed = [new if f.id == memory else f for f in facts]
      cases.append((chat, record, seen, facts, fixed))
    with concurrent.futures.ThreadPoolExecutor(8) as pool:  # a model takes seconds, so the replays run side by side
      replays = [[pool.submit(deciders[r["agent"]], r["case"], given) for given in (facts, fixed)] for _, r, _, facts, fixed in cases]
      answers = [[f.result() for f in pair] for pair in replays]
    for (chat, record, seen, _, fixed), (control, replay) in zip(cases, answers):
      doubt = ""
      if record.get("person") and replay.outcome != record["outcome"]:
        state, doubt = "needs a person", f"{record['person']} decided this case, so only a person can change it."
      elif control.outcome != record["outcome"]:
        state, doubt = "needs a person", "The agent did not repeat its own answer on the same facts, so its replay proves nothing."
      elif replay.outcome != record["outcome"]:
        state = "changes"
      else:
        state = "stands"
      item = {
          "kind": NOTICE, "case": record["case"]["id"], "agent": record["agent"], "tell": record["tell"], "state": state,
          "was": record["outcome"], "now": replay.outcome, "reason": replay.reason, "said_used": seen[0]["used"],
          "memory": memory, "saw": seen[0]["text"], "old_hash": seen[0]["hash"], "new_hash": new.hash, "recall": report["id"],
          "doubt": doubt,
      }
      report["affected"].append(item)
      if state != "needs a person":
        # what stands from now on, so that a second correction of the same fact finds it again
        receipts = [dataclasses.asdict(f) | {"used": f.id in replay.used} for f in fixed]
        item = item | {"decision": record | {"outcome": replay.outcome, "reason": replay.reason, "receipts": receipts, "shares": replay.shares}}
      said = {
          "changes": f"To {record['tell']}: {item['case']} was '{item['was']}' and is now '{item['now']}'. {replay.reason}",
          "stands": f"{item['case']} saw the wrong fact, but '{item['was']}' stands.",
          "needs a person": f"To {record['tell']}: please review {item['case']}. {doubt}",
      }[state]
      self.save(chat, record["agent"], f"Recall of memory {memory}: {why}", said, item)
      if state != "needs a person" and record.get("shared_as") and replay.shares and replay.shares != record["shares"]:
        spread.append((record["shared_as"], replay.shares, f"{item['case']} changed"))
    self.save(self.home, "recall", f"Correct a fact: {old.text} -> {new.text}",
              f"{len(report['affected'])} of {report['checked']} decisions saw it.", report)
    # after the loop, so that a decision that saw both facts is replayed on top of this correction
    if depth < MAX_DEPTH:
      report = report | {"spread": [self.recall(m, t, w, deciders, report["id"], depth + 1) for m, t, w in spread]}
    return report
