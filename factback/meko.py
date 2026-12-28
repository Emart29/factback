"""A small client for Meko's MCP endpoint. Works with Meko on this computer and with Meko Cloud."""
import itertools
import json
import os
import urllib.error
import urllib.request


class MekoError(RuntimeError):
  pass


class Meko:

  def __init__(self, url: str | None = None, token: str | None = None):
    self.url = url or os.environ.get("MEKO_URL", "http://127.0.0.1:7777/mcp")
    self.token = token or os.environ["MEKO_TOKEN"]
    self.session, self.ids, self.tools = None, itertools.count(1), None
    # a proxy must not see calls to this computer
    local = "://127.0.0.1" in self.url or "://localhost" in self.url
    self.http = urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if local else []))
    self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "factback", "version": "0.1"}})

  def rpc(self, method: str, params: dict) -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": f"Bearer {self.token}"}
    if self.session:
      headers["Mcp-Session-Id"] = self.session
    body = json.dumps({"jsonrpc": "2.0", "id": next(self.ids), "method": method, "params": params}).encode()
    try:
      with self.http.open(urllib.request.Request(self.url, body, headers), timeout=60) as r:
        self.session = r.headers.get("Mcp-Session-Id") or self.session
        text = r.read().decode()
    except urllib.error.HTTPError as exc:
      raise MekoError(f"{method}: HTTP {exc.code}") from None
    if not text.lstrip().startswith("{"):
      text = [x[5:] for x in text.splitlines() if x.startswith("data:")][-1]
    reply = json.loads(text)
    if "error" in reply:
      raise MekoError(f"{method}: {reply['error'].get('message')}")
    return reply["result"]

  def has(self, tool: str) -> bool:
    """Says if this Meko has a tool. Some are only in Meko Cloud."""
    if self.tools is None:
      self.tools = {t["name"] for t in self.rpc("tools/list", {})["tools"]}
    return tool in self.tools

  def call(self, tool: str, /, **args) -> dict:
    """Runs one tool. An error in the reply is raised, so it is never read as an empty result."""
    result = self.rpc("tools/call", {"name": tool, "arguments": {k: v for k, v in args.items() if v is not None}})
    text = result["content"][0]["text"] if result.get("content") else "{}"
    try:
      reply = json.loads(text)
    except ValueError:
      raise MekoError(f"{tool}: {text[:200]}") from None
    if result.get("isError") or (isinstance(reply, dict) and reply.get("error")):
      raise MekoError(f"{tool}: {reply.get('error')} {reply.get('detail') or ''}".strip())
    return reply
