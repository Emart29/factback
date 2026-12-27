"""Tells people when a decision made for them has changed.

What to send is worked out from the records: a person is told when what stands now differs from what they were last told.
So nobody hears twice about one change, and a change that is undone before anything was sent stays quiet.

Messages go to web addresses that take a JSON body with a "text" field, such as a Slack incoming webhook. The addresses
are secrets, so they stay in a file on this computer. They are not saved in Meko or shown on the screen.
"""
import concurrent.futures
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from factback.desk import Desk

TIMEOUT = 10


class NoRedirect(urllib.request.HTTPRedirectHandler):

  def redirect_request(self, *args):
    return None  # a message goes to the address in the file or nowhere


def local(host: str) -> bool:
  try:
    return host == "localhost" or ipaddress.ip_address(host).is_loopback
  except ValueError:
    return False


def read_people(path: str) -> dict[str, str]:
  """Reads the address of each person: {"Ngozi (stores)": "https://..."}."""
  with open(path, encoding="utf-8") as f:
    people = json.load(f)
  if not isinstance(people, dict):
    raise ValueError(f"{path} must hold one object with a name and an address for each person")
  for name, url in people.items():
    parts = urllib.parse.urlsplit(str(url))
    if not parts.hostname or parts.scheme != "https" and not (parts.scheme == "http" and local(parts.hostname)):
      raise ValueError(f"the address of {name} must start with https://")  # without the address, which is a secret
  return people


def standing(d: dict[str, Any]) -> list[str]:
  """What a person has to know about a decision: the answer, and the recall that asks for a review, if one does."""
  return [d["now"]["outcome"], d["events"][-1]["recall"] if d["status"] == "needs a person" else ""]


def pending(s: dict[str, Any]) -> list[dict[str, Any]]:
  """Lists who has to be told what, one entry for each person."""
  people: dict[str, dict[str, Any]] = {}
  for d in s["decisions"]:
    before = d["told"][-1]["state"] if d["told"] else [d["first"]["outcome"], ""]
    now = standing(d)
    # an answer that other agents build on reached them as a shared fact, which the recall has corrected already
    if now == before or d["first"]["shared_as"] and not now[1]:
      continue
    if now[1]:
      line = f"please review it. It is still \"{now[0]}\" for now. {d['events'][-1]['doubt']}"
    elif now[0] != before[0]:
      line = f"\"{before[0]}\" is now \"{now[0]}\". {d['now']['reason']}"
    else:
      line = f"it has been reviewed, and \"{now[0]}\" stands. {d['now']['reason']}"
    entry = people.setdefault(d["tell"], {"person": d["tell"], "items": []})
    entry["items"].append({"case": d["id"], "title": d["title"], "line": line, "state": now})
  for entry in people.values():
    n = len(entry["items"])
    head = f"Factback: news about {'a decision' if n == 1 else f'{n} decisions'} made for you."
    entry["text"] = "\n".join([head, *(f"- {x['case']}, {x['title']}: {x['line']}" for x in entry["items"])])
  return list(people.values())


def post(url: str, text: str) -> str:
  """Sends one message. Returns why it failed, or nothing."""
  # Slack reads <...> as a link or a call to everyone, and a fact may hold any text
  safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
  handlers = [NoRedirect()]
  if local(urllib.parse.urlsplit(url).hostname or ""):
    handlers.append(urllib.request.ProxyHandler({}))
  ask = urllib.request.Request(url, json.dumps({"text": safe}).encode(), {"Content-Type": "application/json"})
  try:
    with urllib.request.build_opener(*handlers).open(ask, timeout=TIMEOUT):
      return ""
  except urllib.error.HTTPError as exc:
    return f"the address answered {exc.code}"
  except (OSError, ValueError):
    return "the address could not be reached"


def send(desk: Desk, notices: list[dict[str, Any]], people: dict[str, str]) -> list[dict[str, str]]:
  """Sends every notice whose person has an address and records what arrived.

  What fails stays pending, so sending again tries only that. If this program stops after a message has arrived and
  before the record is saved, the message goes out once more: a double message is better than a lost one.
  """
  ready = [n for n in notices if n["person"] in people]
  with concurrent.futures.ThreadPoolExecutor(8) as pool:
    errors = list(pool.map(lambda n: post(people[n["person"]], n["text"]), ready))
  for n, error in zip(ready, errors):
    if not error:
      record(desk, n, "message")
  return [{"person": n["person"], "error": e} for n, e in zip(ready, errors)]


def record(desk: Desk, notice: dict[str, Any], how: str) -> None:
  for x in notice["items"]:
    desk.told(x["case"], notice["person"], x["line"], x["state"], how)
