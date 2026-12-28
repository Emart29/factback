"""Serves the screen on this computer: python -m factback [--datapack ID] [--port 8900]"""
import argparse
import http.server
import json
import os
import pathlib
import secrets
import threading
import urllib.parse
import time

from factback import audit, demo, documents, learning, model, notify
from factback.desk import Desk
from factback.meko import Meko, MekoError

PAGE = pathlib.Path(__file__).with_name("page.html")


class Handler(http.server.BaseHTTPRequestHandler):
  """The screen of one desk. A subclass says which desk, under which names it is reached, and who decides."""
  desk: Desk
  lock: threading.Lock  # one Meko session, one call at a time
  hosts: set[str]
  deciders: dict
  people: dict[str, str] = {}  # the address that takes messages for each person
  note = ""  # said at the top of the screen
  largest = 400_000  # bytes of a file that may be sent

  def reply(self, code: int, kind: str, body: str) -> None:
    data = body.encode()
    self.send_response(code)
    self.send_header("Content-Type", f"{kind}; charset=utf-8")
    self.send_header("Content-Length", str(len(data)))
    self.send_header("Cache-Control", "no-store")
    self.end_headers()
    self.wfile.write(data)

  def handle_safely(self, work) -> None:
    # another site's page must not reach this server through the visitor's browser
    if self.headers.get("Host") not in self.hosts:
      return self.reply(403, "text/plain", "wrong host")
    try:
      with self.lock:
        work()
    except documents.Changed as exc:
      self.reply(409, "application/json", json.dumps({"error": str(exc)}))
    except (KeyError, TypeError, ValueError):
      self.reply(400, "application/json", json.dumps({"error": "The request is not valid."}))
    except (MekoError, model.ModelError, OSError) as exc:
      self.reply(502, "application/json", json.dumps({"error": str(exc)}))

  def do_GET(self) -> None:
    self.handle_safely(self.get)

  def do_POST(self) -> None:
    self.handle_safely(self.post)

  def state(self) -> dict:
    s = audit.state(self.desk)
    for n in s["notices"]:
      n["has_address"] = n["person"] in self.people
    return s | {"note": self.note}

  def get(self) -> None:
    if self.path == "/":
      self.reply(200, "text/html", PAGE.read_text())
    elif self.path == "/api/state":
      self.reply(200, "application/json", json.dumps(self.state()))
    elif self.path == "/audit":
      self.reply(200, "text/html", audit.report(audit.state(self.desk)))
    elif self.path.startswith("/explain?case="):
      now, case = audit.state(self.desk), urllib.parse.unquote(self.path.split("=", 1)[1])
      if not any(d["id"] == case for d in now["decisions"]):
        return self.reply(404, "text/plain", "not found")
      self.reply(200, "text/html", audit.explain_page(now, case))
    else:
      self.reply(404, "text/plain", "not found")

  def post(self) -> None:
    if self.path not in ("/api/recall", "/api/rule", "/api/send", "/api/told", "/api/compare", "/api/file", "/api/order", "/api/supply") or self.headers.get("Content-Type") != "application/json":
      return self.reply(404, "text/plain", "not found")
    size = int(self.headers["Content-Length"])
    if size > (self.largest if self.path in ("/api/compare", "/api/file") else 20_000):
      raise ValueError
    ask = json.loads(self.rfile.read(size))
    if self.path in ("/api/compare", "/api/file"):
      name, text = str(ask["name"]), str(ask["text"])
      if not text.strip():
        raise ValueError
      if self.path == "/api/compare":
        return self.reply(200, "application/json", json.dumps(documents.compare(self.desk, name, text)))
      why = str(ask["why"]).strip()
      if not why:
        raise ValueError
      fixes = [{k: str(f[k]) for k in ("memory", "hash", "text", "line")} for f in ask["fixes"]]
      return self.reply(200, "application/json", json.dumps(documents.replace(self.desk, name, text, str(ask["base"]), fixes, why, self.deciders)))
    if self.path == "/api/order":
      vendor, item, person = (" ".join(str(ask[k]).split())[:80] for k in ("vendor", "item", "person"))
      amount = int(ask["amount"])
      if not (vendor and item and person and 0 < amount < 10**9):
        raise ValueError
      return self.reply(200, "application/json", json.dumps({"case": demo.order(self.desk, vendor, amount, item, person, self.deciders)}))
    if self.path == "/api/supply":
      case, person, why = (str(ask[k]).strip() for k in ("case", "person", "why"))
      texts = documents.lines(str(ask["text"]))
      if not (person and why and 0 < len(texts) <= 10 and any(m["case"]["id"] == case for _, m in self.desk.standing())):
        raise ValueError
      done = self.desk.supply(case, texts, person, why, self.deciders)
      return self.reply(200, "application/json", json.dumps(done | {"searches": learning.verify(self.desk, case)}))
    if self.path == "/api/send":
      return self.reply(200, "application/json", json.dumps(notify.send(self.desk, audit.state(self.desk)["notices"], self.people)))
    if self.path == "/api/told":
      # the text the visitor saw must still be the news, or they told the person something else
      notice = next((n for n in audit.state(self.desk)["notices"] if n["person"] == ask["person"] and n["text"] == ask["text"]), None)
      if not notice:
        raise ValueError
      notify.record(self.desk, notice, "in person")
      return self.reply(200, "application/json", "{}")
    if self.path == "/api/rule":
      case, outcome, why, person = (str(ask[k]).strip() for k in ("case", "outcome", "why", "person"))
      if not (case and outcome and why and person):
        raise ValueError
      ruling = self.desk.rule(case, outcome, why, person, self.deciders, str(ask.get("shares") or "").strip())
      return self.reply(200, "application/json", json.dumps(ruling))
    memory, text, why = (str(ask[k]).strip() for k in ("memory", "text", "why"))
    if not (memory and text and why):
      raise ValueError
    self.reply(200, "application/json", json.dumps(self.desk.recall(memory, text, why, self.deciders)))

  def log_message(self, *args) -> None:
    pass


def main() -> None:
  p = argparse.ArgumentParser(prog="factback")
  p.add_argument("--datapack", help="open this datapack; without it, a new one is filled with the example")
  p.add_argument("--port", type=int, default=8900)
  p.add_argument("--db", default=os.environ.get("FACTBACK_DB"), help="keep a copy of the decisions in this Postgres")
  p.add_argument("--people", help="a JSON file with the web address that takes messages for each person")
  p.add_argument("--agents", choices=["rules", "model"], default="rules", help="model needs OPENAI_API_KEY")
  a = p.parse_args()
  people = notify.read_people(a.people) if a.people else {}
  deciders = model.DECIDERS if a.agents == "model" else demo.DECIDERS
  if a.datapack:
    desk = Desk.open(Meko(), a.datapack)
  else:
    desk = Desk.create(Meko(), f"factback-example-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}")
    demo.fill(desk, deciders, demo.NOTES if a.agents == "model" else ())
  if a.db:
    from factback.index import Index  # needs psycopg, which nothing else does
    desk.attach(Index(a.db, desk.datapack))
  screen = type("Screen", (Handler,), {"desk": desk, "lock": threading.Lock(), "deciders": deciders, "people": people,
                                       "hosts": {f"127.0.0.1:{a.port}", f"localhost:{a.port}"}})
  server = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), screen)
  print(f"Factback is at http://127.0.0.1:{a.port} (datapack {desk.datapack})", flush=True)
  server.serve_forever()


if __name__ == "__main__":
  main()
