"""Run against a real Meko: set MEKO_TOKEN (and MEKO_URL when it is not on this computer)."""
import os
import re
import uuid

import pytest

from factback import audit, demo
from factback.desk import FACT, KIND, NOTICE, Desk, Verdict
from factback.meko import Meko, MekoError

pytestmark = pytest.mark.skipif("MEKO_TOKEN" not in os.environ, reason="needs a running Meko")


def limit_rule(case, facts):
  """Stands in for a model: approves what is under the vendor's credit limit."""
  for f in facts:
    m = re.search(rf"{case['vendor']} credit limit is \$(\d+)", f.text)
    if m:
      ok = case["amount"] <= int(m[1])
      return Verdict("approve" if ok else "refuse", f"{case['amount']} against a limit of {m[1]}", [f.id])
  return Verdict("refuse", "no limit on file", [])


def silent_rule(case, facts):
  v = limit_rule(case, facts)
  return Verdict(v.outcome, v.reason, [])  # does not admit what it used


@pytest.fixture
def desk():
  d = Desk.create(Meko(), f"test-{uuid.uuid4().hex[:8]}")
  yield d
  d.meko.call("datapack_delete", datapack_id=d.datapack, conversation_id=d.home)


def buy(desk, n, vendor, amount, rule=limit_rule, agent="approver"):
  return desk.decide(agent, {"id": f"PO-{n}", "vendor": vendor, "amount": amount}, f"{vendor} credit limit", rule, f"buyer{n}@example.com")


def test_only_the_decisions_that_change_are_reopened(desk):
  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  desk.learn("vendor-desk", "Birch credit limit is $5000")
  assert buy(desk, 1, "Acme", 8000)["outcome"] == "approve"
  assert buy(desk, 2, "Acme", 500)["outcome"] == "approve"
  assert buy(desk, 3, "Birch", 4000)["outcome"] == "approve"
  report = desk.recall(acme, "Acme credit limit is $900", "typing error in the vendor file", {"approver": limit_rule})
  state = {x["case"]: (x["state"], x["said_used"]) for x in report["affected"]}
  assert report["checked"] == 3
  assert state["PO-1"] == ("changes", True) and state["PO-2"] == ("stands", True)
  assert state.get("PO-3", ("stands", False)) == ("stands", False)  # shown the fact, did not need it
  told = {m["case"]: m["tell"] for _, m in desk.turns(NOTICE) if m["state"] == "changes"}
  assert told == {"PO-1": "buyer1@example.com"}


def test_each_correction_reopens_only_what_saw_that_version(desk):
  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000)
  first = desk.recall(acme, "Acme credit limit is $900", "typing error", {"approver": limit_rule})
  assert [x["case"] for x in first["affected"]] == ["PO-1"]
  assert buy(desk, 2, "Acme", 800)["outcome"] == "approve"
  again = desk.recall(acme, "Acme credit limit is $700", "second correction", {"approver": limit_rule})
  # PO-1 was refused by the first recall, which used the second wrong version too, and stays refused
  assert [(x["case"], x["state"]) for x in again["affected"]] == [("PO-1", "stands"), ("PO-2", "changes")]


def test_a_second_correction_reopens_the_corrected_decision(desk):
  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000)
  rules = {"approver": limit_rule}
  desk.recall(acme, "Acme credit limit is $900", "typing error", rules)
  item = desk.recall(acme, "Acme credit limit is $8500", "the first figure was nearly right", rules)["affected"][0]
  assert (item["was"], item["now"], item["state"]) == ("refuse", "approve", "changes")


def test_a_decider_that_hides_its_source_is_still_caught(desk):
  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000, silent_rule)
  item = desk.recall(acme, "Acme credit limit is $900", "typing error", {"approver": silent_rule})["affected"][0]
  assert item["state"] == "changes" and item["said_used"] is False


def test_an_unstable_decider_goes_to_a_person(desk):
  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000)
  flip = lambda case, facts: Verdict("refuse", "changed its mind", [])
  item = desk.recall(acme, "Acme credit limit is $900", "typing error", {"approver": flip})["affected"][0]
  assert item["state"] == "needs a person"


def test_a_made_up_source_is_recorded(desk):
  desk.learn("vendor-desk", "Acme credit limit is $9000")
  record = buy(desk, 1, "Acme", 10, lambda case, facts: Verdict("approve", "trust me", ["not-a-memory"]))
  assert record["unknown"] == ["not-a-memory"]


def test_every_decision_is_found_past_one_page(desk):
  for n in range(55):
    desk.meko.call("conversation_create", agent_id="other", session_id=f"x{n}", title="other", datapack_id=desk.datapack)
  desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000)
  for n in range(55):
    desk.meko.call("conversation_create", agent_id="other", session_id=f"y{n}", title="other", datapack_id=desk.datapack)
  assert len(desk.turns(KIND)) == 1


def test_an_error_is_not_an_empty_answer(desk):
  with pytest.raises(MekoError):
    desk.meko.call("memory_get_by_id", memory_id=str(uuid.uuid4()), agent_id="x", conversation_id=desk.home, datapack_id=desk.datapack)


def test_a_correction_follows_the_chain(desk):
  demo.fill(desk)
  made = desk.turns(KIND)
  assert len(made) == 12 and not any(m["unknown"] for _, m in made)
  limit = next(m for _, m in desk.turns(FACT) if m["text"].startswith("Acme Steel: the credit"))
  report = desk.recall(limit["memory"], "Acme Steel: the credit limit is $900.", "a zero too many", demo.DECIDERS)
  assert [(x["case"], x["state"]) for x in report["affected"] if x["state"] != "stands"] == [("VC-1", "changes")]
  (child,) = report["spread"]
  assert child["parent"] == report["id"] and child["now"] == "Acme Steel is cleared for orders up to $900."
  changed = {x["case"]: (x["was"], x["now"]) for x in child["affected"] if x["state"] == "changes"}
  assert changed == {"PO-201": ("approve", "refuse"), "PO-205": ("send to a manager", "refuse"), "PO-208": ("approve", "refuse")}
  assert {"PO-202", "PO-209"} <= {x["case"] for x in child["affected"] if x["state"] == "stands"}



def test_an_edit_made_in_meko_itself_is_noticed_and_repaired(desk):
  acme = desk.learn("vendor-desk", "Acme credit limit is $9000")
  buy(desk, 1, "Acme", 8000)
  assert audit.state(desk)["stale"] == []
  desk.meko.call("memory_update", memory_id=acme, text="Acme credit limit is $900", agent_id="vendor-desk",
                 conversation_id=desk.home, datapack_id=desk.datapack)
  assert audit.state(desk)["stale"] == [{"case": "PO-1", "memory": acme, "saw": "Acme credit limit is $9000", "now": "Acme credit limit is $900"}]
  item = desk.recall(acme, "Acme credit limit is $900", "edited in Meko", {"approver": limit_rule})["affected"][0]
  assert item["state"] == "changes" and audit.state(desk)["stale"] == []


def test_the_audit_is_built_from_what_meko_holds(desk):
  demo.fill(desk)
  before = audit.state(desk)
  assert len(before["facts"]) == 10 and {d["status"] for d in before["decisions"]} == {"as made"}
  limit = next(f for f in before["facts"] if f["text"].startswith("Acme Steel: the credit"))
  desk.recall(limit["id"], "Acme Steel: the credit limit is $900.", "a <b>zero</b> too many", demo.DECIDERS)
  after = audit.state(Desk.open(desk.meko, desk.datapack))
  status = {d["id"]: d["status"] for d in after["decisions"]}
  assert [k for k, v in status.items() if v == "changed"] == ["VC-1", "PO-201", "PO-205", "PO-208"]
  assert status["PO-202"] == "checked" and status["PO-206"] != "changed" and after["stale"] == []
  assert next(f for f in after["facts"] if f["id"] == limit["id"])["was"] == ["Acme Steel: the credit limit is $9,000."]
  page = audit.report(after)
  assert "PO-205" in page and "<b>zero" not in page


def test_the_facts_an_answer_relies_on_follow_the_replay(desk):
  demo.fill(desk)
  limit = next(f for f in audit.state(desk)["facts"] if f["text"].startswith("Acme Steel: the credit"))
  desk.recall(limit["id"], "Acme Steel: the credit limit is $900.", "typing error", demo.DECIDERS)
  order = next(d for d in audit.state(desk)["decisions"] if d["id"] == "PO-205")
  used = lambda m: {x["text"] for x in m["receipts"] if x["used"]}
  assert used(order["first"]) == {"Acme Steel is cleared for orders up to $9,000.", "Orders above $5,000 need a manager."}
  assert used(order["now"]) == {"Acme Steel is cleared for orders up to $900."}
