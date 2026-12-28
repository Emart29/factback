"""Uses Meko's self-learning log: how well the searches of the agents were answered, and whether an added fact helped.

Only Meko Cloud keeps that log. On a local Meko these functions return nothing, and the rest works without them.
"""
from typing import Any

from factback.desk import VERIFIED, Desk

WEAK = ("low", "mid")


def verify(desk: Desk, case: str) -> list[dict[str, str]]:
  """Repeats the weak searches of a decision after facts were added, and records how each is answered now."""
  record = next(m for _, m in desk.standing() if m["case"]["id"] == case)
  weak = {x["query"] for x in record.get("searches", []) if x["quality"] in WEAK}
  if not weak or not desk.meko.has("selflearning_verify"):
    return []
  place = {"datapack_id": desk.datapack, "conversation_id": desk.home}
  rows = desk.meko.call("selflearning_query_log", band=",".join(WEAK), **place)["rows"]
  found = []
  for query, log in {x["query"]: x["id"] for x in rows if x["query"] in weak and x["agent_id"] == record["agent"]}.items():
    now = desk.meko.call("selflearning_verify", log_id=log, **place)
    found.append({"query": query, "before": now["before"]["band"], "after": now["after"]["band"]})
  if found:
    said = "; ".join(f"{x['query']}: {x['before']} -> {x['after']}" for x in found)
    desk.save(desk.home, "recall", f"Repeat the searches of {case}", said, {"kind": VERIFIED, "case": case, "searches": found})
  return found
