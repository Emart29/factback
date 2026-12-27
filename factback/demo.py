"""The example: a purchase desk. Checkers clear vendors, an approver decides orders from what the checkers shared.

The agents here are plain rules that stand in for a model. They use the same interface.
"""
import re

from factback import documents
from factback.desk import Desk, Verdict

FACTS = [
    ("vendor-desk", "Acme Steel: the credit limit is $9,000."),
    ("vendor-desk", "Birch Timber: the credit limit is $5,000."),
    ("vendor-desk", "Cobalt Tools: the credit limit is $20,000."),
    ("legal-desk", "Acme Steel: insurance is valid until 30 June 2027."),
    ("legal-desk", "Birch Timber: insurance is valid until 31 March 2027."),
    ("legal-desk", "Cobalt Tools: insurance is valid until 15 May 2027."),
    ("finance-desk", "Orders above $5,000 need a manager."),
]
FILES = {"vendor-desk": "credit-limits.txt", "legal-desk": "insurance.txt", "finance-desk": "purchase-policy.txt"}
# facts in free text, which only a model can weigh
NOTES = [
    ("legal-desk", "The maker recalled the anchor bolts that Acme Steel sells. Do not buy them until new ones are certified."),
    ("site-desk", "Birch Timber: the last two deliveries of scaffold boards came more than a week late."),
]
ORDERS = [
    ("PO-201", "Acme Steel", 4200, "roof brackets", "Ngozi (stores)"),
    ("PO-202", "Acme Steel", 650, "floor plates", "Tunde (workshop)"),
    ("PO-203", "Birch Timber", 3100, "scaffold boards", "Amina (site 2)"),
    ("PO-204", "Cobalt Tools", 1800, "drill sets", "Tunde (workshop)"),
    ("PO-205", "Acme Steel", 7800, "column splices", "Bola (site 1)"),
    ("PO-206", "Birch Timber", 6400, "roof trusses", "Bola (site 1)"),
    ("PO-207", "Cobalt Tools", 12500, "hoist rental", "Amina (site 2)"),
    ("PO-208", "Acme Steel", 2300, "anchor bolts", "Bola (site 1)"),
    ("PO-209", "Acme Steel", 300, "washers", "Ngozi (stores)"),
]


def money(text: str) -> int:
  return int(text.replace(",", ""))


def find(facts, pattern):
  for f in facts:
    m = re.search(pattern, f.text)
    if m:
      return f, m
  return None, None


def checker(case, facts):
  vendor = case["vendor"]
  limit, m = find(facts, rf"{vendor}: the credit limit is \$([\d,]+)")
  cover, until = find(facts, rf"{vendor}: insurance is valid until ([\w ]+)\.")
  if not limit or not cover:
    return Verdict("hold", f"The file on {vendor} has no credit limit or no insurance.", [], f"{vendor} is on hold.")
  return Verdict(f"cleared up to ${m[1]}", f"{vendor} has a credit limit of ${m[1]} and insurance until {until[1]}.",
                 [limit.id, cover.id], f"{vendor} is cleared for orders up to ${m[1]}.")


def approver(case, facts):
  vendor, amount = case["vendor"], case["amount"]
  clear, m = find(facts, rf"{vendor} is cleared for orders up to \$([\d,]+)")
  rule, above = find(facts, r"Orders above \$([\d,]+) need a manager")
  if not clear:
    return Verdict("refuse", f"{vendor} is not cleared.", [])
  if amount > money(m[1]):
    return Verdict("refuse", f"${amount:,} is over the ${m[1]} that {vendor} is cleared for.", [clear.id])
  if rule and amount > money(above[1]):
    return Verdict("send to a manager", f"{vendor} is cleared for ${m[1]}, and ${amount:,} is over the ${above[1]} that needs a manager.",
                   [clear.id, rule.id])
  return Verdict("approve", f"${amount:,} is within the ${m[1]} that {vendor} is cleared for.", [clear.id])


DECIDERS = {"vendor-checker": checker, "approver": approver}


def fill(desk: Desk, deciders=None, notes=()) -> None:
  deciders = deciders or DECIDERS
  for author, name in FILES.items():
    text = "\n".join(t for a, t in FACTS if a == author) + "\n"
    kept = documents.put(desk, author, name, text)
    for line in documents.lines(text):
      desk.learn(author, line, document={"name": name, "hash": kept, "line": line})
  for author, text in notes:
    desk.learn(author, text)
  for n, vendor in enumerate(dict.fromkeys(o[1] for o in ORDERS), 1):
    desk.decide("vendor-checker", {"id": f"VC-{n}", "vendor": vendor, "title": f"Clear {vendor} as a vendor", "date": "26 December 2026"},
                f"{vendor} credit limit insurance", deciders["vendor-checker"], "the approver")
  for key, vendor, amount, item, person in ORDERS:
    desk.decide("approver", {"id": key, "vendor": vendor, "amount": amount, "title": f"{item.capitalize()} from {vendor}, ${amount:,}"},
                [f"{vendor} cleared for orders; {item}", "when an order needs a manager"], deciders["approver"], person)
