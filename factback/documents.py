"""Files that facts came from. When a new version of a file arrives, finds the facts it no longer supports.

A file is kept in Meko as an artifact, which Meko names by the SHA-256 of its bytes. A fact remembers the file and the
line that it came from. Nothing here guesses whether a fact is true: it only says that the file no longer has the line.
"""
import base64
import difflib
import hashlib
import json
from typing import Any

from factback.desk import DOCUMENT, FACT, RECALL, Decider, Desk

CLOSE = 0.6  # how alike two lines must be before the new one is offered as the correction


class Changed(ValueError):
  """The records moved on after the visitor looked at them."""


def lines(text: str) -> list[str]:
  return [x.strip() for x in text.splitlines() if x.strip()]


def put(desk: Desk, author: str, name: str, text: str) -> str:
  """Keeps one version of a file. Returns the hash that names it."""
  data = text.encode()
  kept = desk.meko.call("artifact_put", filename=name, content_type="text/plain", content_base64=base64.b64encode(data).decode(),
                        agent_id=author, conversation_id=desk.home, datapack_id=desk.datapack)["content_hash"]
  if kept != hashlib.sha256(data).hexdigest():
    raise RuntimeError("Meko kept other bytes than it was given.")
  desk.save(desk.home, "recall", f"{author} filed {name}", f"Version {kept[:8]}",
            {"kind": DOCUMENT, "name": name, "author": author, "hash": kept})
  return kept


def get(desk: Desk, content_hash: str) -> str:
  row = desk.meko.call("artifact_get", content_hash=content_hash, agent_id="recall", conversation_id=desk.home, datapack_id=desk.datapack)
  data = base64.b64decode(row["content_base64"])
  if hashlib.sha256(data).hexdigest() != content_hash:
    raise RuntimeError("The file in Meko is not the one that was filed.")
  return data.decode()


def learn(desk: Desk, author: str, name: str, line: str, text: str = "") -> str:
  """Shares a fact from a file. The line must be in the newest version, so that nobody can cite what is not there."""
  newest = files(desk)[name]
  if line not in lines(newest["text"]):
    raise ValueError(f"{name} has no such line: {line}")
  return desk.learn(author, text or line, document={"name": name, "hash": newest["hash"], "line": line})


def files(desk: Desk, history=None) -> dict[str, dict[str, Any]]:
  """Returns the newest version of each file, with the number of versions and its text."""
  found = {}
  for when, _, m in history if history is not None else desk.history():
    if m["kind"] == DOCUMENT:
      found[m["name"]] = {"name": m["name"], "author": m["author"], "hash": m["hash"], "when": when,
                          "versions": found.get(m["name"], {"versions": 0})["versions"] + 1}
  return {k: v | {"text": get(desk, v["hash"])} for k, v in found.items()}


def origins(history) -> dict[str, dict[str, str]]:
  """Returns the file and the line that each fact came from last."""
  return {m["memory"]: m["document"] for _, _, m in history if m["kind"] in (FACT, RECALL) and m.get("document")}


def unsupported(origin: dict[str, dict[str, str]], now: dict[str, str], name: str, text: str) -> list[str]:
  """Returns the facts from this file whose line is gone. `now` is the text of each fact as it stands."""
  have = set(lines(text))
  return [k for k, d in origin.items() if d["name"] == name and k in now and d["line"] not in have and now[k] not in have]


def compare(desk: Desk, name: str, text: str) -> dict[str, Any]:
  """Says what a new version of a file would mean. Changes nothing."""
  history = desk.history()
  old, origin = files(desk, history)[name], origins(history)
  now = {k: desk.current(k) for k, d in origin.items() if d["name"] == name}
  lost = unsupported(origin, {k: f.text for k, f in now.items()}, name, text)
  fresh = [x for x in lines(text) if x not in lines(old["text"])]
  pairs = sorted(((difflib.SequenceMatcher(None, origin[k]["line"], x, autojunk=False).ratio(), k, x) for k in lost for x in fresh), reverse=True)
  offer = {}
  for score, k, x in pairs:
    if score >= CLOSE and k not in offer and x not in offer.values():
      offer[k] = x
  seen = [{r["id"] for r in m["receipts"]} for _, m in desk.standing(history)]
  return {"name": name, "base": old["hash"], "facts": [
      {"memory": k, "was": now[k].text, "hash": now[k].hash, "old_line": origin[k]["line"], "line": offer.get(k, ""),
       # a fact in its own words is not rewritten here: the person does that
       "text": offer.get(k, "") if now[k].text == origin[k]["line"] else now[k].text, "decisions": sum(k in s for s in seen)}
      for k in lost]}


def replace(desk: Desk, name: str, text: str, base: str, fixes: list[dict[str, str]], why: str, deciders: dict[str, Decider]) -> list[dict[str, Any]]:
  """Files a new version, then corrects each fact that a person agreed to and replays the decisions that saw it.

  The rest stay listed as unsupported. The new version is filed first, so an interruption leaves facts listed, not lost.
  """
  old = files(desk)[name]
  if old["hash"] != base:
    raise Changed("Someone filed another version of this file in the meantime. Compare again.")
  lost = {x["memory"]: x for x in compare(desk, name, text)["facts"]}
  for f in fixes:
    if f["memory"] not in lost or lost[f["memory"]]["hash"] != f["hash"]:
      raise Changed("One of these facts has changed in the meantime. Compare again.")
    if not f["text"].strip() or f["line"] not in lines(text):
      raise ValueError("Each correction needs its text and a line of the new file.")
  kept = put(desk, old["author"], name, text)
  return [desk.recall(f["memory"], f["text"].strip(), why, deciders, document={"name": name, "hash": kept, "line": f["line"]}) for f in fixes]
