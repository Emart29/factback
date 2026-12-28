"""Files that facts came from. When a new version of a file arrives, finds the facts it no longer supports.

A file is kept in Meko as an artifact, which Meko names by the SHA-256 of its bytes. A fact remembers the file and the
line that it came from. Nothing here guesses whether a fact is true: it only says that the file no longer has the line.

A handbook is a longer file that nobody splits into facts. It goes into Meko's knowledge base as well, where agents find
its sections, and each section that a decision was shown is a receipt like any other. When a new version changes a
section, the decisions that saw it are replayed.
"""
import base64
import difflib
import hashlib
import json
import re
import time
import urllib.request
import uuid
from typing import Any

from factback.desk import DOCUMENT, FACT, PASSAGE, RECALL, Decider, Desk

INDEXING = 60  # seconds to wait until Meko has indexed a handbook
CLOSE = 0.6  # how alike two lines must be before the new one is offered as the correction


class Changed(ValueError):
  """The records moved on after the visitor looked at them."""


def lines(text: str) -> list[str]:
  return [x.strip() for x in text.splitlines() if x.strip()]


def sections(text: str) -> dict[str, str]:
  """Splits a handbook at its "## " headings."""
  parts = re.split(r"^## +(.+?) *$", text, flags=re.M)[1:]
  found = {head: body.strip() for head, body in zip(parts[::2], parts[1::2])}
  if not found or len(found) != len(parts) // 2 or not all(found.values()):
    raise ValueError("A handbook needs sections that start with ##, each with its own name and some text.")
  return found


def index(desk: Desk, author: str, name: str, data: bytes) -> None:
  """Puts a handbook in the datapack's knowledge base and waits until agents can find it."""
  place = {"conversation_id": desk.home, "datapack_id": desk.datapack, "agent_id": author}
  to = desk.meko.call("knowledgebase_upload_document", filename=name, size=len(data), content_hash=hashlib.sha256(data).hexdigest(),
                      content_head_base64=base64.b64encode(data[:3072]).decode(), **place)
  if to.get("url"):
    mark = uuid.uuid4().hex
    field = f'--{mark}\r\nContent-Disposition: form-data; name="{{}}"{{}}\r\n\r\n'
    body = b"".join(field.format(k, "").encode() + str(v).encode() + b"\r\n" for k, v in to["fields"].items())
    body += field.format("file", '; filename="handbook"').encode() + data + f"\r\n--{mark}--\r\n".encode()
    opener = desk.meko.http if to["url"].startswith("http://127.0.0.1") else urllib.request.build_opener()
    opener.open(urllib.request.Request(to["url"], body, {"Content-Type": f"multipart/form-data; boundary={mark}"}), timeout=30).close()
  end = time.monotonic() + INDEXING
  while True:
    now = desk.meko.call("knowledgebase_document_status", document_key=to["key"], **place)
    if now["state"] == "completed":
      return
    if now["state"] == "failed" or time.monotonic() > end:
      raise RuntimeError(f"Meko did not index {name}: {now.get('message') or now['state']}")
    time.sleep(1)


def forget(desk: Desk, gone: list[str]) -> None:
  """Takes older versions of a handbook out of the knowledge base. What they said stays in the artifacts and the records."""
  old = set()
  for text in gone:
    for x in desk.meko.call("knowledgebase_search", query=text, agent_id="recall", conversation_id=desk.home, datapack_id=desk.datapack,
                            limit=10)["results"]:
      body = " ".join(x["chunk_text"].partition("\n\n")[2].split())
      if body and body in " ".join(text.split()) and not desk.cited(x["chunk_text"]):
        old.add(x["document_id"])
  for key in old:
    desk.meko.call("knowledgebase_delete_document", document_id=key, conversation_id=desk.home, datapack_id=desk.datapack)


def put(desk: Desk, author: str, name: str, text: str, handbook: bool = False) -> str:
  """Keeps one version of a file. Returns the hash that names it."""
  parts = {"sections": sections(text)} if handbook else {}
  data = text.encode()
  kept = desk.meko.call("artifact_put", filename=name, content_type="text/plain", content_base64=base64.b64encode(data).decode(),
                        agent_id=author, conversation_id=desk.home, datapack_id=desk.datapack)["content_hash"]
  if kept != hashlib.sha256(data).hexdigest():
    raise RuntimeError("Meko kept other bytes than it was given.")
  if handbook:
    index(desk, author, name, data)
  desk.save(desk.home, "recall", f"{author} filed {name}", f"Version {kept[:8]}",
            {"kind": DOCUMENT, "name": name, "author": author, "hash": kept} | parts)
  if handbook:
    desk.sections = None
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
      found[m["name"]] = {"name": m["name"], "author": m["author"], "hash": m["hash"], "when": when, "handbook": "sections" in m,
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
  seen = [{r["id"] for r in m["receipts"]} for _, m in desk.standing(history)]
  if old["handbook"]:
    before, after = sections(old["text"]), sections(text)
    facts = {head: desk.current(f"{PASSAGE}{name}#{head}") for head in before if before[head] != after.get(head)}
    return {"name": name, "base": old["hash"], "handbook": True, "fresh": [h for h in after if h not in before], "facts": [
        {"memory": f.id, "was": f.text, "hash": f.hash, "old_line": h, "line": h if h in after else "",
         "text": Desk.passage(f.id, after.get(h, ""), f.author).text, "decisions": sum(f.id in s for s in seen)} for h, f in facts.items()]}
  now = {k: desk.current(k) for k, d in origin.items() if d["name"] == name}
  lost = unsupported(origin, {k: f.text for k, f in now.items()}, name, text)
  fresh = [x for x in lines(text) if x not in lines(old["text"])]
  pairs = sorted(((difflib.SequenceMatcher(None, origin[k]["line"], x, autojunk=False).ratio(), k, x) for k in lost for x in fresh), reverse=True)
  offer = {}
  for score, k, x in pairs:
    if score >= CLOSE and k not in offer and x not in offer.values():
      offer[k] = x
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
  if old["handbook"]:  # the handbook itself is the source, so every section that changed is corrected
    was = {k: desk.current(k) for k in lost}
    put(desk, old["author"], name, text, handbook=True)
    forget(desk, [f.text.split(": ", 1)[1] for f in was.values()])
    return [desk.recall(k, "", why, deciders, was=f) for k, f in was.items()]
  for f in fixes:
    if f["memory"] not in lost or lost[f["memory"]]["hash"] != f["hash"]:
      raise Changed("One of these facts has changed in the meantime. Compare again.")
    if not f["text"].strip() or f["line"] not in lines(text):
      raise ValueError("Each correction needs its text and a line of the new file.")
  kept = put(desk, old["author"], name, text)
  return [desk.recall(f["memory"], f["text"].strip(), why, deciders, document={"name": name, "hash": kept, "line": f["line"]}) for f in fixes]
