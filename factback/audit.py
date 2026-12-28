"""Reads back everything that Meko holds about the decisions, for the screen and for the audit report."""
import concurrent.futures
import datetime
import html
from typing import Any

from factback import documents
from factback.desk import DOCUMENT, FACT, KIND, NOTICE, PASSAGE, RECALL, RULING, TOLD, VERIFIED, Desk
from factback.meko import MekoError
from factback.notify import pending


def state(desk: Desk) -> dict[str, Any]:
  facts, decisions, recalls, verified = {}, {}, [], []
  history = desk.history()
  for when, _, m in history:
    if m["kind"] == FACT:
      facts[m["memory"]] = {"id": m["memory"], "author": m["author"], "source": m["source"], "text": m["text"], "was": [],
                            "when": when}
    elif m["kind"] == DOCUMENT and "sections" in m:
      for head in m["sections"]:
        key = f"{PASSAGE}{m['name']}#{head}"
        facts[key] = {"was": [], "when": when} | facts.get(key, {}) | {
            "id": key, "author": m["author"], "source": "", "text": "", "section": True, "document": {"name": m["name"], "hash": m["hash"], "line": head}}
    elif m["kind"] == VERIFIED:
      verified.append(m | {"when": when})
    elif m["kind"] == KIND:
      decisions[m["case"]["id"]] = {
          "id": m["case"]["id"], "title": m["case"].get("title") or m["case"]["id"], "agent": m["agent"], "tell": m["tell"],
          "when": when, "first": m, "now": m, "status": "as made", "events": [], "told": [],
      }
    elif m["kind"] in (NOTICE, RULING):
      d = decisions[m["case"]]
      d["events"].append({k: v for k, v in m.items() if k != "decision"} | {"when": when})
      d["now"] = m.get("decision", d["now"])
      if m["kind"] == RULING:
        d["status"] = "decided by a person"
      elif m["state"] == "needs a person":
        d["status"] = "needs a person"
      elif d["now"]["outcome"] != d["first"]["outcome"]:
        d["status"] = "changed"
      else:
        d["status"] = "checked"
    elif m["kind"] == TOLD:
      decisions[m["case"]]["told"].append(m | {"when": when})
    elif m["kind"] == RECALL:
      recalls.append(m | {"when": when})
      if m["memory"] in facts and m["was"] != m["now"]:
        facts[m["memory"]]["was"].append(m["was"])

  hashes = {}
  with concurrent.futures.ThreadPoolExecutor(8) as pool:
    reads = {key: pool.submit(desk.current, key) for key in facts}
  for key, fact in facts.items():
    try:
      now = reads[key].result()
      fact["text"], hashes[key] = now.text, now.hash
    except MekoError as exc:
      if "not_found" not in str(exc):
        raise
      fact["gone"] = True
  stale = [
      {"case": d["id"], "memory": x["id"], "saw": x["text"], "now": facts[x["id"]]["text"]}
      for d in decisions.values() for x in d["now"]["receipts"] if x["id"] in hashes and x["hash"] != hashes[x["id"]]
  ]
  origin = documents.origins(history)
  for key in origin.keys() & facts.keys():
    facts[key]["document"] = origin[key]
  files = documents.files(desk, history)
  for name, f in files.items():
    f["unsupported"] = documents.unsupported(origin, {k: v["text"] for k, v in facts.items() if "gone" not in v}, name, f["text"])
  s = {"files": list(files.values()), "facts": list(facts.values()), "decisions": list(decisions.values()), "recalls": recalls, "verified": verified, "stale": stale, "waiting": len(desk.waiting)}
  return s | {"notices": pending(s)}


def tokens(s: dict[str, Any]) -> dict[str, int]:
  """Adds up what a model used: for the decisions, for the checks after a correction, and for each answer on average."""
  size = lambda xs: sum(x["input"] + x["output"] for x in xs)
  first = [d["first"]["tokens"] for d in s["decisions"] if d["first"].get("tokens")]
  again = [x for d in s["decisions"] for e in d["events"] for x in e.get("tokens", [])]
  return {"decisions": size(first), "again": size(again), "each": round(size(first) / len(first)) if first else 0}


def day(when: str) -> str:
  return datetime.datetime.fromisoformat(when[:19]).strftime("%-d %b %Y, %H:%M UTC")


def table(head: list[str], rows: list[list[str]]) -> str:
  if not rows:
    return "<p>None.</p>"
  cells = lambda tag, row: "<tr>" + "".join(f"<{tag}>{html.escape(str(x))}</{tag}>" for x in row) + "</tr>"
  return f"<div class=scroll><table>{cells('th', head)}{''.join(cells('td', r) for r in rows)}</table></div>"


def who(author: str) -> str:
  """Names an agent or a desk, or a person by their own name, at the start of a sentence."""
  return f"The {author.replace('-', ' ')}" if "-" in author else author


def explain(s: dict[str, Any], case: str) -> list[tuple[str, list[str]]]:
  """Tells one decision as a short story for a reader who knows nothing about agents.

  Every sentence is put together from the saved records. No model writes it, so it says nothing the records do not.
  """
  made = {d["id"]: d for d in s["decisions"]}
  facts = {f["id"]: f for f in s["facts"]}
  d = made[case]
  first, now, name = d["first"], d["now"], d["agent"].replace("-", " ")
  steps = [("The question", [f"{d['title']}. On {day(d['when'])}, the {name} agent had to decide this for {d['tell']}."])]

  used = [x for x in first["receipts"] if x["used"]]
  saw = [f"It was shown {len(first['receipts'])} shared facts and said it used {len(used)}."]
  for x in used:
    source = made.get(facts.get(x["id"], {}).get("source"))
    origin = f" That came from an earlier decision, {source['id']} ({source['title']})." if source else ""
    if facts.get(x["id"], {}).get("section"):
      saw.append(f"\u201c{x['text']}\u201d This is a section of {facts[x['id']]['document']['name']}.")
      continue
    paper = facts.get(x["id"], {}).get("document")
    shared = f"shared this from the file {paper['name']}" if paper else "shared this"
    saw.append(f"\u201c{x['text']}\u201d {who(x['author'])} {shared}.{origin}")
  if first["unknown"]:
    saw.append(f"It also named {len(first['unknown'])} source it was never shown, so read its reason with care.")
  steps += [("What the agent knew", saw), ("What it decided", [f"{first['outcome'].capitalize()}. {first['reason']}"])]

  since = []
  for e in d["events"]:
    if e["kind"] == RULING:
      since.append(f"{e['person']} looked at it and decided: {e['now']}. {e['reason']}")
      continue
    why = next((r["why"] for r in s["recalls"] if r["id"] == e["recall"]), "")
    if e.get("added"):
      after = f"changed from {e['was']} to {e['now']}" if e["state"] == "changes" else "stayed the same"
      since.append(f"It had not been told this: \u201c{e['added']}\u201d Where that came from: {why.rstrip('.')}. " +
                   (e["doubt"] if e["state"] == "needs a person" else f"The agent decided again with it, and the answer {after}."))
      continue
    which = "One of those facts" if e["said_used"] else "A fact that it was shown, but said it did not use,"
    fixed = f"{which} was wrong: \u201c{e['saw']}\u201d Reason for the correction: {why.rstrip('.')}."
    if e["memory"].startswith(PASSAGE):
      fixed = f"The handbook changed. It used to say this: \u201c{e['saw']}\u201d Where the new version came from: {why.rstrip('.')}."
    if e["state"] == "changes":
      since.append(f"{fixed} The agent decided again with only that changed, and the answer changed from {e['was']} to {e['now']}.")
    elif e["state"] == "stands":
      since.append(f"{fixed} The agent decided again with only that changed, and the answer stayed the same.")
    else:
      since.append(f"{fixed} {e['doubt']}")
  steps.append(("What happened after", since or ["None of the facts it saw has been corrected."]))

  if d["status"] == "needs a person":
    stands = [f"The answer is still {now['outcome']}, but a person has to look at it."]
  else:
    stands = [f"{now['outcome'].capitalize()}. {now['reason']}"]
  if any(x["case"] == case for x in s["stale"]) and d["status"] != "needs a person":
    stands.append("A fact it rests on has changed since, and it has not been checked again yet.")
  if d["told"]:
    stands.append(f"{d['told'][-1]['person']} was told on {day(d['told'][-1]['when'])}.")
  steps.append(("Where it stands now", stands))
  return steps


def explain_page(s: dict[str, Any], case: str) -> str:
  title = next(d["title"] for d in s["decisions"] if d["id"] == case)
  body = "".join(f"<li><h2>{html.escape(head)}</h2>{''.join(f'<p>{html.escape(x)}</p>' for x in lines)}</li>" for head, lines in explain(s, case))
  return f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>{html.escape(case)} explained</title><style>
body{{font:18px/1.55 system-ui,sans-serif;max-width:680px;margin:40px auto;padding:0 20px;color:#17211d;background:#fff}}
h1{{font-size:28px;line-height:1.25;margin:0 0 4px}}h2{{font-size:19px;margin:0 0 4px}}ol{{padding-left:28px}}li{{margin:26px 0}}li::marker{{font-weight:700}}
p{{margin:0 0 8px}}.how{{font-size:15px;color:#52605a}}a{{color:#0b5d47}}</style><h1>{html.escape(title)}</h1>
<p class=how>{html.escape(case)}, explained from its saved records. No AI wrote this page.</p><ol>{body}</ol>
<p class=how><a href="/">Back to all decisions</a></p></html>"""


def report(s: dict[str, Any]) -> str:
  """Writes the audit report as one page that prints well."""
  made = s["decisions"]
  hidden = [d for d in made if any(e.get("state") == "changes" and not e["said_used"] and not e.get("added") for e in d["events"])]
  invented = [d for d in made if d["first"]["unknown"]]
  count = lambda status: sum(d["status"] == status for d in made)
  lost = {k for f in s["files"] for k in f["unsupported"]}
  paper = {f["id"]: f["document"]["name"] for f in s["facts"] if f.get("document")}
  used = tokens(s)
  searches = [x["quality"] for d in made for x in d["first"].get("searches", []) if x["quality"]]
  short = lambda key: key.split("#")[-1] if key.startswith(PASSAGE) else key[:8]
  receipts = [
      [d["id"], x["text"], x["author"], paper.get(x["id"], ""), "yes" if x["used"] else "no", short(x["id"]), x["hash"][:8]]
      for d in made for x in d["first"]["receipts"]
  ]
  return f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Factback audit report</title><style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:32px auto;padding:0 20px;color:#17211d;background:#fff}}
h1{{font-size:28px;margin:0}}h2{{font-size:18px;margin:32px 0 8px}}.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{text-align:left;vertical-align:top;padding:6px 10px 6px 0;border-bottom:1px solid #d5ddd8}}
td:first-child{{white-space:nowrap}}</style><h1>Audit report</h1>
<p>Built from the records in Meko. {len(made)} decisions by {len({d["agent"] for d in made})} agents, {sum(not f.get("section") for f in s["facts"])} shared facts,
{len(s["recalls"])} corrections. {count("changed")} decisions changed, {count("needs a person")} wait for a person.</p>
<h2>Checks</h2>{table(["Check", "Result"], [
    ["Decisions that stand on a fact that has since changed", ", ".join(sorted({x["case"] for x in s["stale"]})) or "none"],
    ["People who have not been told of a change yet", ", ".join(n["person"] for n in s["notices"]) or "none"],
    ["Facts that their file no longer says", ", ".join(f["text"] for f in s["facts"] if f["id"] in lost) or "none"],
    ["Decisions that named a source they were never shown", ", ".join(d["id"] for d in invented) or "none"],
    ["Decisions that changed with a fact the agent did not say it used", ", ".join(d["id"] for d in hidden) or "none"],
    ["Records that Meko accepted and does not show yet", s["waiting"] or "none"],
    ["Memories that Meko wrote itself, kept out of every decision", len({x for d in made for x in d["first"].get("aside", [])}) or "none"],
    ["How well Meko answered the searches behind the decisions", ", ".join(f"{searches.count(q)} {q}" for q in ("high", "mid", "low") if q in searches) or "not measured here"],
    ["Tokens the agents used", f"{used['decisions']:,} to decide, {used['again']:,} to check again" if used["decisions"] else "none, the agents follow plain rules"],
    ["Decisions made without any fact", ", ".join(d["id"] for d in made if not d["first"]["receipts"]) or "none"],
])}
<h2>Decisions</h2>{table(["Case", "Agent", "Made", "First answer", "Answer now", "State", "Reason now"], [
    [d["id"], d["agent"], day(d["when"]), d["first"]["outcome"], d["now"]["outcome"], d["status"], d["now"]["reason"]] for d in made])}
<h2>Corrections</h2>{table(["When", "Was", "Now", "Why", "Decisions that saw it", "Changed"], [
    [day(m["when"]), m["was"] or "not known", m["now"], m["why"], len(m["affected"]), ", ".join(x["case"] for x in m["affected"] if x["state"] == "changes") or "none"]
    for m in s["recalls"]])}
<h2>Searches repeated after facts were added</h2><p>Meko rates how well its records answer a search.</p>{table(["When", "Case", "Search", "Before", "After"], [
    [day(m["when"]), m["case"], x["query"], x["before"], x["after"]] for m in s["verified"] for x in m["searches"]])}
<h2>Changes found</h2>{table(["Made for", "Case", "Was", "Now", "Reason"], [
    [e["tell"], d["id"], e["was"], e["now"] if e["state"] == "changes" else "please review", e["reason"]]
    for d in made for e in d["events"] if e.get("state", "stands") != "stands"])}
<h2>Who was told</h2>{table(["When", "Person", "Case", "What", "How"], [
    [day(t["when"]), t["person"], d["id"], t["line"], t["how"]] for d in made for t in d["told"]])}
<h2>Decided by a person</h2>{table(["When", "Case", "Person", "Was", "Now", "Reason"], [
    [day(e["when"]), d["id"], e["person"], e["was"], e["now"], e["reason"]] for d in made for e in d["events"] if e["kind"] == RULING])}
<h2>Files</h2>{table(["File", "Filed by", "Newest version", "Versions", "Fingerprint", "Facts taken from it"], [
    [f["name"], f["author"], day(f["when"]), f["versions"], f["hash"][:16], sum(x == f["name"] for x in paper.values())] for f in s["files"]])}
<h2>Receipts</h2><p>What each decision was shown when it was made. The last two columns are the start of the memory's id in Meko and of
the fingerprint of its text.</p>{table(["Case", "Fact", "Shared by", "From file", "Agent said it used it", "Memory", "Version"], receipts)}</html>"""
