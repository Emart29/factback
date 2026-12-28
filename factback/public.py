"""Serves the example to visitors on the web: python -m factback.public

Every visitor works in a datapack of their own, on a Meko that runs beside this server, and it is deleted after an hour
without use. Nothing a visitor types reaches another visitor, a cloud account or a model: the agents follow plain rules
here, and no message can be sent. Set FACTBACK_HOSTS to the names the site is reached by, with commas between them. On
Railway its public name is known already.
"""
import collections
import http.cookies
import http.server
import os
import secrets
import threading
import time

from factback import demo
from factback.__main__ import Handler
from factback.desk import Desk
from factback.meko import Meko, MekoError

READY = int(os.environ.get("FACTBACK_READY", "2"))  # datapacks filled before a visitor asks
SEATS = int(os.environ.get("FACTBACK_SEATS", "40"))  # visitors at one time; the one away longest makes room
IDLE = 3600  # seconds without use before a visitor's datapack is deleted
STEPS = 100  # requests of a visitor that may change something, in all
NOTE = ("This is a public demo with an invented company. You work in your own copy, which is deleted after an hour without use. "
        "The agents follow plain rules here, so no AI model runs. Meko runs beside this page.")


class Seat:

  def __init__(self, desk: Desk):
    self.desk, self.lock, self.used, self.steps = desk, threading.Lock(), time.monotonic(), 0


class Room:
  """Keeps filled datapacks ready, and gives each visitor one."""

  def __init__(self):
    self.seats, self.lock = {}, threading.Lock()
    self.ready, self.more = collections.deque(), threading.Condition(self.lock)

  def fill(self) -> None:
    """Runs for ever: fills datapacks, and deletes those that nobody uses any more."""
    while True:
      try:
        with self.more:
          old = [k for k, s in self.seats.items() if time.monotonic() - s.used > IDLE]
          gone = [self.seats.pop(k) for k in old]
          short = len(self.ready) < READY
          if not short and not gone:
            self.more.wait(60)
            continue
        for seat in gone:
          self.drop(seat)
        if short:
          desk = Desk.create(Meko(), f"visitor-{secrets.token_hex(8)}")
          demo.fill(desk)
          with self.more:
            self.ready.append(desk)
            self.more.notify_all()
      except (MekoError, OSError, RuntimeError) as exc:
        print(f"could not prepare a datapack: {exc}", flush=True)
        time.sleep(5)

  @staticmethod
  def drop(seat: Seat) -> None:
    try:
      seat.desk.meko.call("datapack_delete", datapack_id=seat.desk.datapack, conversation_id=seat.desk.home)
    except (MekoError, OSError) as exc:
      print(f"could not delete a datapack: {exc}", flush=True)

  def seat(self, key: str) -> Seat | None:
    with self.lock:
      found = self.seats.get(key)
      if found:
        found.used = time.monotonic()
      return found

  def sit(self) -> tuple[str, Seat] | None:
    """Gives a new visitor a datapack, or nothing if none is ready in time."""
    gone = None
    with self.more:
      if not self.more.wait_for(lambda: self.ready, timeout=25):
        return None
      if len(self.seats) >= SEATS:
        gone = self.seats.pop(min(self.seats, key=lambda k: self.seats[k].used))
      key, seat = secrets.token_urlsafe(24), Seat(self.ready.popleft())
      self.seats[key] = seat
      self.more.notify_all()
    if gone:
      threading.Thread(target=self.drop, args=(gone,), daemon=True).start()
    return key, seat


class Visit(Handler):
  """Finds the visitor's own desk, then shows the ordinary screen."""
  room: Room
  deciders = demo.DECIDERS
  note = NOTE
  largest = 20_000
  timeout = 30

  def say(self, code: int, text: str, **headers) -> None:
    data = text.encode()
    self.send_response(code)
    self.send_header("Content-Type", "text/html; charset=utf-8" if text.startswith("<") else "text/plain; charset=utf-8")
    self.send_header("Content-Length", str(len(data)))
    for k, v in headers.items():
      self.send_header(k.replace("_", "-"), v)
    self.end_headers()
    self.wfile.write(data)

  def visit(self, method: str) -> None:
    if self.path == "/health":  # the host's own check, which comes by another name
      return self.say(200, "ok")
    if self.headers.get("Host") not in self.hosts:
      return self.say(403, "wrong host")
    cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", "")).get("factback")
    seat = self.room.seat(cookie.value) if cookie else None
    if not seat:
      if method == "POST" or self.path.startswith("/api/"):
        return self.say(410, '{"error": "Your copy of the demo has been deleted. Reload the page for a new one."}')
      if self.path != "/":
        return self.say(302, "", Location="/")
      if "Mozilla" not in self.headers.get("User-Agent", ""):  # link checkers and other programs need no datapack
        return self.say(200, "Factback demo. Open this page in a browser.")
      got = self.room.sit()
      if not got:
        return self.say(503, "<!doctype html><meta http-equiv=refresh content=10><p>A copy of the demo is being prepared. This page reloads by itself.", Retry_After="10")
      return self.say(302, "", Location="/", Set_Cookie=f"factback={got[0]}; Path=/; HttpOnly; Secure; SameSite=Lax")
    if method == "POST":
      seat.steps += 1
      if seat.steps > STEPS:
        return self.say(429, '{"error": "This copy of the demo has reached its limit."}')
    self.desk, self.lock = seat.desk, seat.lock
    super().do_GET() if method == "GET" else super().do_POST()

  def do_GET(self) -> None:
    self.visit("GET")

  def do_POST(self) -> None:
    self.visit("POST")


def main() -> None:
  port = int(os.environ.get("PORT", "8080"))
  hosts = {h.strip() for h in (os.environ.get("FACTBACK_HOSTS") or os.environ.get("RAILWAY_PUBLIC_DOMAIN") or f"localhost:{port},127.0.0.1:{port}").split(",") if h.strip()}
  room = Room()
  threading.Thread(target=room.fill, daemon=True).start()
  print(f"Factback demo on port {port} for {', '.join(sorted(hosts))}", flush=True)
  http.server.ThreadingHTTPServer(("0.0.0.0", port), type("Door", (Visit,), {"room": room, "hosts": hosts})).serve_forever()


if __name__ == "__main__":
  main()
