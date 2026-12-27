"""An optional copy of the decisions and their receipts in Postgres. Set FACTBACK_DB to a connection string.

Meko holds the records. The copy answers one question fast: which decisions stand on an old version of this fact? With
it, a recall reads only those, and not every conversation. It is rebuilt from Meko each time a datapack is opened, so a
write that failed half way is repaired, and it can be dropped at any time. It runs on the YugabyteDB database of a Meko
datapack or on any other Postgres.
"""
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

TABLES = """
CREATE TABLE IF NOT EXISTS factback_decisions (
  datapack text, chat text, case_id text, agent text NOT NULL, tell text NOT NULL, outcome text NOT NULL,
  reason text NOT NULL, position bigint NOT NULL, record jsonb NOT NULL, PRIMARY KEY (datapack, chat, case_id));
CREATE TABLE IF NOT EXISTS factback_receipts (
  datapack text, memory text, chat text, case_id text, version text NOT NULL, said_used boolean NOT NULL,
  PRIMARY KEY (datapack, memory, chat, case_id));
"""


class Index:

  def __init__(self, url: str, datapack: str):
    self.db = psycopg.connect(url, autocommit=True, connect_timeout=15, client_encoding="utf8")
    self.datapack = datapack
    self.db.execute(TABLES)

  def rebuild(self, decisions: list[tuple[str, dict[str, Any]]]) -> None:
    """Replaces everything held for this datapack."""
    with self.db.transaction():
      for name in ("factback_receipts", "factback_decisions"):
        self.db.execute(f"DELETE FROM {name} WHERE datapack = %s", (self.datapack,))
      for chat, record in decisions:
        self.put(chat, record)

  def put(self, chat: str, record: dict[str, Any]) -> None:
    """Stores a decision as it stands now, in place of what it was."""
    case = record["case"]["id"]
    with self.db.transaction():
      self.db.execute(
          "INSERT INTO factback_decisions VALUES (%s, %s, %s, %s, %s, %s, %s,"
          " (SELECT coalesce(max(position), 0) + 1 FROM factback_decisions WHERE datapack = %s), %s)"
          " ON CONFLICT (datapack, chat, case_id) DO UPDATE SET outcome = excluded.outcome, reason = excluded.reason,"
          " record = excluded.record",
          (self.datapack, chat, case, record["agent"], record["tell"], record["outcome"], record["reason"], self.datapack,
           Jsonb(record)))
      self.db.execute("DELETE FROM factback_receipts WHERE datapack = %s AND chat = %s AND case_id = %s", (self.datapack, chat, case))
      for x in {x["id"]: x for x in record["receipts"]}.values():
        self.db.execute("INSERT INTO factback_receipts VALUES (%s, %s, %s, %s, %s, %s)",
                        (self.datapack, x["id"], chat, case, x["hash"], x["used"]))

  def count(self) -> int:
    return self.db.execute("SELECT count(*) FROM factback_decisions WHERE datapack = %s", (self.datapack,)).fetchone()[0]

  def on_other_version(self, memory: str, version: str) -> list[tuple[str, dict[str, Any]]]:
    """Finds the decisions that stand on any other version of a fact, in the order they were made."""
    return self.db.execute(
        "SELECT d.chat, d.record FROM factback_receipts r JOIN factback_decisions d USING (datapack, chat, case_id)"
        " WHERE r.datapack = %s AND r.memory = %s AND r.version <> %s ORDER BY d.position",
        (self.datapack, memory, version)).fetchall()
