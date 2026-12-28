"""The handbook in the knowledge base, facts that were missing, token counts and self-learning, against a real Meko."""
import pytest

from factback import audit, demo, documents, learning
from factback.desk import Verdict
from tests.test_desk import buy, desk, limit_rule, pytestmark  # noqa: F401

BOOK = "# Handbook\n\n## Rentals\nHoists and cranes are rented by the week.\n\n## Deliveries\nCount every delivery on the day it arrives.\n"
STOPPED = BOOK.replace("Hoists and cranes are rented by the week.", "All hoist and crane rentals are stopped until the safety inspection.")
RENTALS = "passage:book.md#Rentals"


def rent(desk, n):
  case = {"id": f"PO-{n}", "vendor": "Cobalt Tools", "amount": 900, "title": "Hoist rental from Cobalt Tools, $900"}
  return desk.decide("approver", case, "Cobalt Tools cleared for orders; hoist rental", demo.approver, "Amina")


def test_a_new_handbook_reopens_what_saw_the_section_it_changed(desk):
  desk.learn("vendor-checker", "Cobalt Tools is cleared for orders up to $20,000.")
  documents.put(desk, "finance-desk", "book.md", BOOK, handbook=True)
  first = rent(desk, 1)
  assert first["outcome"] == "approve" and RENTALS in [x["id"] for x in first["receipts"]]
  found = documents.compare(desk, "book.md", STOPPED)
  assert [(f["memory"], f["decisions"]) for f in found["facts"]] == [(RENTALS, 1)] and not found["fresh"]
  report, = documents.replace(desk, "book.md", STOPPED, found["base"], [], "memo of the safety officer", demo.DECIDERS)
  assert [(x["case"], x["state"], x["now"]) for x in report["affected"]] == [("PO-1", "changes", "refuse")]
  assert "rented by the week" in report["was"] and "stopped" in report["now"]
  assert rent(desk, 2)["outcome"] == "refuse"  # agents find only the new version
  s = audit.state(desk)
  assert not s["stale"] and next(f for f in s["facts"] if f["id"] == RENTALS)["was"] == [report["was"]]
  assert "The handbook changed" in str(audit.explain(s, "PO-1")) and "Rentals</td>" in audit.report(s)


def test_an_older_handbook_in_the_knowledge_base_is_not_used(desk):
  documents.put(desk, "finance-desk", "book.md", BOOK, handbook=True)
  documents.put(desk, "finance-desk", "book.md", STOPPED, handbook=True)  # without taking the old one out
  texts = [f.text for f in desk.facts("approver", "hoist rental", desk.home).facts]
  assert "Rentals: All hoist and crane rentals are stopped until the safety inspection." in texts
  assert not any("by the week" in t for t in texts)


def test_a_handbook_needs_named_sections():
  for bad in ("no headings", "## A\none\n## A\ntwo\n", "## A\n\n## B\ntext\n"):
    with pytest.raises(ValueError):
      documents.sections(bad)


def test_a_missing_fact_is_added_and_followed(desk):
  desk.learn("vendor-desk", "Acme Steel: the credit limit is $9,000.")
  key = demo.order(desk, "Delta Cranes", 4000, "tower crane parts", "Bola", demo.DECIDERS)
  now = lambda: {d["id"]: d["now"]["outcome"] for d in audit.state(desk)["decisions"]}
  assert key == "PO-1" and now() == {"VC-1": "hold", "PO-1": "refuse"}
  desk.supply("VC-1", ["Delta Cranes: the credit limit is $10,000.", "Delta Cranes: insurance is valid until 31 May 2027."], "Emeka",
              "The papers arrived", demo.DECIDERS)
  assert now() == {"VC-1": "cleared up to $10,000", "PO-1": "approve"}
  s = audit.state(desk)
  assert "It had not been told this" in str(audit.explain(s, "VC-1")) and "not known</td>" in audit.report(s)
  assert demo.order(desk, "delta cranes", 100, "bolts", "Bola", demo.DECIDERS) == "PO-2" and now()["PO-2"] == "approve"


def test_tokens_are_kept_with_the_decision_and_given_to_meko(desk, monkeypatch):
  sent, real = [], desk.meko.call
  monkeypatch.setattr(desk.meko, "has", lambda tool: True)
  monkeypatch.setattr(desk.meko, "call", lambda tool, /, **a: sent.append(a) if tool == "track_token_usage" else real(tool, **a))

  def model(case, facts):
    v = limit_rule(case, facts)
    v.tokens = {"model": "m", "input": 100, "output": 10}
    return v

  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000, model)
  desk.recall(acme, "Acme credit limit is $900", "typing error", {"approver": model})
  assert [a["input_tokens"] for a in sent] == [100] * 3 and all(a["message_id"] for a in sent)
  assert audit.tokens(audit.state(desk)) == {"decisions": 110, "again": 220, "each": 110}


def test_weak_searches_are_repeated_after_a_fact_was_added(desk, monkeypatch):
  """Stands in for the self-learning tools, which only Meko Cloud has."""
  real = desk.meko.call

  def call(tool, /, **a):
    if tool == "selflearning_query_log":
      return {"rows": [{"id": "1", "query": "Acme credit limit", "agent_id": "approver"}, {"id": "2", "query": "other", "agent_id": "approver"}]}
    if tool == "selflearning_verify":
      assert a["log_id"] == "1"
      return {"before": {"band": "mid"}, "after": {"band": "high"}}
    reply = real(tool, **a)
    return reply | {"match_quality": "mid"} if tool == "context_search" else reply

  monkeypatch.setattr(desk.meko, "call", call)
  monkeypatch.setattr(desk.meko, "has", lambda tool: True)
  buy(desk, 1, "Acme", 8000, lambda case, facts: Verdict("refuse", "nothing on file", []))
  assert learning.verify(desk, "PO-1") == [{"query": "Acme credit limit", "before": "mid", "after": "high"}]
  page = audit.report(audit.state(desk))
  assert "1 mid" in page and "<td>mid</td><td>high</td>" in page
