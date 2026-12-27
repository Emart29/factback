"""Files that facts came from, against a real Meko."""
import pytest

from factback import audit, demo, documents
from factback.desk import NOTICE
from tests.test_desk import buy, desk, limit_rule, pytestmark  # noqa: F401

LIMITS = "Credit limits\nAcme credit limit is $9000\nBirch credit limit is $5000\n"
RULES = {"approver": limit_rule}


@pytest.fixture
def filed(desk):
  documents.put(desk, "vendor-desk", "limits.txt", LIMITS)
  return desk, documents.learn(desk, "vendor-desk", "limits.txt", "Acme credit limit is $9000"), documents.learn(
      desk, "vendor-desk", "limits.txt", "Birch credit limit is $5000")


def fixes(found):
  return [{k: f[k] for k in ("memory", "hash", "text", "line")} for f in found["facts"]]


def test_a_new_version_reopens_what_rested_on_the_lines_it_changed(filed):
  desk, acme, birch = filed
  buy(desk, 1, "Acme", 8000)
  buy(desk, 2, "Birch", 4000)
  new = "Credit limits, January\nBirch credit limit is $5000\nAcme credit limit is $900\n"
  found = documents.compare(desk, "limits.txt", new)
  assert [(f["memory"], f["text"]) for f in found["facts"]] == [(acme, "Acme credit limit is $900")]
  assert found["facts"][0]["decisions"] >= 1
  assert desk.current(acme).text == "Acme credit limit is $9000"  # comparing changes nothing
  documents.replace(desk, "limits.txt", new, found["base"], fixes(found), "January list", RULES)
  assert {m["case"] for _, m in desk.turns(NOTICE) if m["state"] == "changes"} == {"PO-1"}
  s = audit.state(desk)
  assert s["files"][0]["versions"] == 2 and s["files"][0]["unsupported"] == []
  assert next(f for f in s["facts"] if f["id"] == acme)["document"]["hash"] == s["files"][0]["hash"]


def test_a_fact_without_a_replacement_stays_listed(filed):
  desk, acme, birch = filed
  found = documents.compare(desk, "limits.txt", "Acme credit limit is $9000\n")
  assert [(f["memory"], f["line"]) for f in found["facts"]] == [(birch, "")]
  documents.replace(desk, "limits.txt", "Acme credit limit is $9000\n", found["base"], [], "Birch left", RULES)
  s = audit.state(desk)
  assert s["files"][0]["unsupported"] == [birch]
  assert "Birch credit limit is $5000" in audit.report(s).split("no longer says")[1].split("</tr>")[0]


def test_two_changed_lines_are_not_mixed_up(filed):
  desk, acme, birch = filed
  found = documents.compare(desk, "limits.txt", "Birch credit limit is $9000\nAcme credit limit is $5000\n")
  assert {f["memory"]: f["line"] for f in found["facts"]} == {acme: "Acme credit limit is $5000", birch: "Birch credit limit is $9000"}


def test_a_line_that_is_not_in_the_file_cannot_be_cited(filed):
  desk, acme, _ = filed
  with pytest.raises(ValueError):
    documents.learn(desk, "vendor-desk", "limits.txt", "Cobalt credit limit is $1")
  found = documents.compare(desk, "limits.txt", "Acme credit limit is $900\n")
  bad = [f | {"line": "not there"} for f in fixes(found)]
  with pytest.raises(ValueError):
    documents.replace(desk, "limits.txt", "Acme credit limit is $900\n", found["base"], bad, "x", RULES)
  assert audit.state(desk)["files"][0]["versions"] == 1  # nothing was filed


def test_an_answer_to_an_old_comparison_is_refused(filed):
  desk, acme, _ = filed
  new = LIMITS.replace("$9000", "$900")
  found = documents.compare(desk, "limits.txt", new)
  desk.recall(acme, "Acme credit limit is $700", "phone call", RULES)
  with pytest.raises(documents.Changed):
    documents.replace(desk, "limits.txt", new, found["base"], fixes(found), "x", RULES)
  documents.put(desk, "vendor-desk", "limits.txt", LIMITS + "Cobalt credit limit is $1\n")
  with pytest.raises(documents.Changed):
    documents.replace(desk, "limits.txt", new, found["base"], [], "x", RULES)


def test_the_example_corrects_a_whole_file(desk):
  demo.fill(desk)
  old = documents.files(desk)["credit-limits.txt"]["text"]
  new = old.replace("$9,000", "$900").replace("$5,000", "$3,000")
  found = documents.compare(desk, "credit-limits.txt", new)
  assert len(found["facts"]) == 2
  documents.replace(desk, "credit-limits.txt", new, found["base"], fixes(found), "New list from the bank", demo.DECIDERS)
  s = audit.state(desk)
  assert not s["stale"]
  changed = {d["id"] for d in s["decisions"] if d["status"] == "changed"}
  assert {"PO-201", "PO-203", "PO-205"} <= changed and "PO-204" not in changed and "PO-207" not in changed
  assert "credit-limits.txt" in str(audit.explain(s, "VC-1"))
