"""The example: a purchase desk. Checkers clear vendors, an approver decides orders from what the checkers shared.

The agents here are plain rules that stand in for a model. They use the same interface.
"""
import datetime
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
# a longer file that the agents search, and that nobody split into facts
HANDBOOK = "purchase-handbook.md"
RULES = """# Purchase handbook

## Rentals
Hoists and cranes are rented by the week, and the operator must hold a licence.

## Safety parts
Keep the certificate of the maker for anchors, brackets and lifting gear in the site file.

## Deliveries
Count and check every delivery on the day it arrives.
"""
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
  stop, _ = find(facts, r"[Hh]oist and crane rentals are stopped")
  if stop and "rental" in case["title"].lower():
    return Verdict("refuse", "The purchase handbook says that hoist and crane rentals are stopped.", [stop.id])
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
  documents.put(desk, "finance-desk", HANDBOOK, RULES, handbook=True)
  for author, text in notes:
    desk.learn(author, text)
  for n, vendor in enumerate(dict.fromkeys(o[1] for o in ORDERS), 1):
    check(desk, f"VC-{n}", vendor, "26 December 2026", deciders)
  for key, vendor, amount, item, person in ORDERS:
    approve(desk, key, vendor, amount, item, person, deciders)


def check(desk: Desk, key: str, vendor: str, date: str, deciders) -> dict:
  return desk.decide("vendor-checker", {"id": key, "vendor": vendor, "title": f"Clear {vendor} as a vendor", "date": date},
                     f"{vendor} credit limit and insurance", deciders["vendor-checker"], "the approver")


def approve(desk: Desk, key: str, vendor: str, amount: int, item: str, person: str, deciders) -> dict:
  return desk.decide("approver", {"id": key, "vendor": vendor, "amount": amount, "title": f"{item[0].upper()}{item[1:]} from {vendor}, ${amount:,}"},
                     [f"{vendor} cleared for orders; {item}", "when an order needs a manager"], deciders["approver"], person)


def order(desk: Desk, vendor: str, amount: int, item: str, person: str, deciders) -> str:
  """Takes a new order. A vendor that nobody has checked is checked first. Returns the order's number."""
  cases = [m["case"] for _, m in desk.standing()]
  number = lambda start: max((int(c["id"][len(start):]) for c in cases if c["id"].startswith(start)), default=0) + 1
  known = {c["vendor"].lower(): c["vendor"] for c in cases}
  if vendor.lower() not in known:
    check(desk, f"VC-{number('VC-')}", vendor, datetime.date.today().strftime("%-d %B %Y"), deciders)
  key = f"PO-{number('PO-')}"
  approve(desk, key, known.get(vendor.lower(), vendor), amount, item, person, deciders)
  return key
