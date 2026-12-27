"""Who is told what, and the sending, against a small web server on this computer."""
import http.server
import json
import threading

import pytest

from factback import audit, demo, notify
from factback.desk import Verdict
from tests.test_desk import desk  # pylint: disable=unused-import  # the fixture

GOOD, BAD = "Acme Steel: the credit limit is $9,000.", "Acme Steel: the credit limit is $900."


@pytest.fixture
def inbox():
  got = []

  class Handler(http.server.BaseHTTPRequestHandler):

    def do_POST(self):
      body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
      code = {"/down": 500, "/moved": 302}.get(self.path, 200)
      if code == 200:
        got.append((self.path, body["text"]))
      self.send_response(code)
      self.send_header("Location", "/elsewhere")
      self.end_headers()

    def log_message(self, *args):
      pass

  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  yield f"http://127.0.0.1:{server.server_port}", got
  server.shutdown()


def correct(desk, text, deciders=None):
  limit = next(f for f in audit.state(desk)["facts"] if f["text"].startswith("Acme Steel: the credit limit"))
  desk.recall(limit["id"], text, "The signed form", deciders or demo.DECIDERS)


def waiting(desk):
  return {n["person"]: [x["case"] for x in n["items"]] for n in audit.state(desk)["notices"]}


def test_only_people_whose_answer_changed_are_told_and_only_once(desk, inbox):
  url, got = inbox
  demo.fill(desk)
  assert waiting(desk) == {}
  correct(desk, BAD)
  assert waiting(desk) == {"Ngozi (stores)": ["PO-201"], "Bola (site 1)": ["PO-205", "PO-208"]}
  people = {"Ngozi (stores)": url + "/n", "Bola (site 1)": url + "/down"}
  sent = notify.send(desk, audit.state(desk)["notices"], people)
  assert {x["person"]: x["error"] for x in sent} == {"Ngozi (stores)": "", "Bola (site 1)": "the address answered 500"}
  assert len(got) == 1 and "PO-201" in got[0][1] and '"approve" is now "refuse"' in got[0][1]
  # what failed stays, and what arrived is not sent again
  assert list(waiting(desk)) == ["Bola (site 1)"]
  notify.send(desk, audit.state(desk)["notices"], people | {"Bola (site 1)": url + "/b"})
  assert waiting(desk) == {} and len(got) == 2
  assert "Ngozi (stores) was told on" in dict(audit.explain(audit.state(desk), "PO-201"))["Where it stands now"][-1]
  # the correction was itself wrong: they believe the new answer, so they hear of the old one
  correct(desk, GOOD)
  assert waiting(desk) == {"Ngozi (stores)": ["PO-201"], "Bola (site 1)": ["PO-205", "PO-208"]}


def test_a_change_undone_before_it_was_sent_stays_quiet(desk):
  demo.fill(desk)
  correct(desk, BAD)
  correct(desk, GOOD)
  assert waiting(desk) == {}


def test_a_review_is_asked_for_and_its_result_told(desk):
  demo.fill(desk)
  odd = lambda case, facts: Verdict("wait", "", []) if case["id"] == "PO-201" else demo.approver(case, facts)
  correct(desk, BAD, demo.DECIDERS | {"approver": odd})
  notice = next(n for n in audit.state(desk)["notices"] if n["person"] == "Ngozi (stores)")
  assert "please review it" in notice["text"]
  notify.record(desk, notice, "in person")
  assert "Ngozi (stores)" not in waiting(desk)
  desk.rule("PO-201", "approve", "The owner agreed.", "Ada", {})
  notice = next(n for n in audit.state(desk)["notices"] if n["person"] == "Ngozi (stores)")
  assert '"approve" stands' in notice["text"]


def test_a_redirect_is_not_followed_and_markup_is_made_harmless(inbox):
  url, got = inbox
  assert notify.post(url + "/moved", "x") == "the address answered 302" and not got
  assert notify.post(url + "/n", "<!channel> a & b") == "" and got == [("/n", "&lt;!channel&gt; a &amp; b")]


def test_addresses_must_be_safe_and_are_not_shown_in_errors(tmp_path):
  f = tmp_path / "people.json"
  f.write_text('{"Ada": "http://example.com/secret"}')
  with pytest.raises(ValueError) as e:
    notify.read_people(str(f))
  assert "Ada" in str(e.value) and "secret" not in str(e.value)
  f.write_text('{"Ada": "http://127.0.0.1.example.com/x"}')
  with pytest.raises(ValueError):
    notify.read_people(str(f))
  f.write_text('{"Ada": "https://example.com/x"}')
  assert notify.read_people(str(f)) == {"Ada": "https://example.com/x"}
