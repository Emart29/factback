"""The public demo: every visitor has a desk of their own, against a real Meko."""
import http.client
import http.server
import json
import threading
import time

import pytest

from factback import public
from factback.meko import MekoError
from tests.test_desk import pytestmark  # noqa: F401


@pytest.fixture
def site(monkeypatch):
  monkeypatch.setattr(public, "READY", 1)
  room = public.Room()
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("Door", (public.Visit,), {"room": room, "hosts": {"demo.test"}}))
  for work in (server.serve_forever, room.fill):
    threading.Thread(target=work, daemon=True).start()

  def ask(path, cookie="", body=None, host="demo.test", agent="Mozilla/5.0"):
    link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=60)
    link.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None,
                 {"Host": host, "User-Agent": agent, "Cookie": cookie, "Content-Type": "application/json"})
    reply = link.getresponse()
    return reply.status, reply.headers, reply.read().decode()

  yield room, ask
  server.shutdown()
  for seat in [*room.seats.values(), *map(public.Seat, room.ready)]:
    room.drop(seat)


def test_visitors_do_not_see_each_other(site):
  room, ask = site
  one, two = (ask("/")[1]["Set-Cookie"].split(";")[0] for _ in range(2))
  assert one != two and ask("/", one)[0] == 200
  code, _, _ = ask("/api/order", one, {"vendor": "Acme Steel", "item": "bolts", "amount": 5, "person": "Bola"})
  mine, other = (json.loads(ask("/api/state", c)[2]) for c in (one, two))
  assert code == 200 and len(mine["decisions"]) == 13 and len(other["decisions"]) == 12
  assert mine["note"] and not mine["notices"]


def test_strangers_get_no_datapack(site):
  room, ask = site
  assert ask("/", host="other.test")[0] == 403 and ask("/health", host="10.0.0.1")[0] == 200
  assert ask("/", agent="curl/8")[0] == 200 and ask("/api/state")[0] == 410 and ask("/audit")[0] == 302
  assert ask("/api/order", "factback=made-up", {})[0] == 410
  assert not room.seats


def test_a_desk_is_deleted_when_nobody_uses_it_and_has_a_limit(site, monkeypatch):
  room, ask = site
  cookie = ask("/")[1]["Set-Cookie"].split(";")[0]
  seat, = room.seats.values()
  seat.steps = public.STEPS
  assert ask("/api/order", cookie, {})[0] == 429
  seat.used = time.monotonic() - public.IDLE - 1
  with room.more:
    room.more.notify_all()
  end = time.monotonic() + 20
  while time.monotonic() < end:
    try:
      seat.desk.meko.call("datapack_describe", datapack_id=seat.desk.datapack, conversation_id=seat.desk.home)
    except MekoError:
      break
    time.sleep(.3)
  else:
    pytest.fail("the datapack is still there")
  assert ask("/api/state", cookie)[0] == 410
