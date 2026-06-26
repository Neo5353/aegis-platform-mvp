
#!/usr/bin/env python3
"""Aegis Platform MVP backend.

A self-contained stdlib HTTP + SQLite implementation of the Aegis operating
model: request intake, editable plans, registry-defined agents, approval gates,
audit evidence, redacted artifacts, metrics, settings, and memory scopes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass
from http import HTTPStatus
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "web"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "aegis.db"
REGISTRY_ROOT = ROOT / "agent-registry"

ACTIONS = {"read", "create", "modify", "delete", "notify", "review"}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def db(path: Path | None = None) -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def row_to_dict(row: sqlite3.Row | None) -> Dict[str, Any] | None:
    return dict(row) if row is not None else None


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[Dict[str, Any]]:
    return [dict(r) for r in rows]


def parse_json_field(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def redact_sensitive(value: str) -> str:
    return re.sub(r"\b\d{2}-?\d{7}\b|\b\d{3}-?\d{2}-?\d{4}\b", "•• ••• ••••", value)


def hash_payload(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  department TEXT NOT NULL,
  can_reveal_spi INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS requests(
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  prompt TEXT NOT NULL,
  owner_id TEXT NOT NULL REFERENCES users(id),
  workflow TEXT NOT NULL,
  status TEXT NOT NULL,
  opened_at TEXT NOT NULL,
  system TEXT NOT NULL,
  compliance_flag TEXT NOT NULL DEFAULT 'standard'
);
CREATE TABLE IF NOT EXISTS plans(
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL UNIQUE REFERENCES requests(id) ON DELETE CASCADE,
  version INTEGER NOT NULL DEFAULT 1,
  approved INTEGER NOT NULL DEFAULT 0,
  graph_json TEXT NOT NULL,
  edited_by TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS steps(
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  title TEXT NOT NULL,
  assigned_agent TEXT NOT NULL,
  target_system TEXT NOT NULL,
  action_class TEXT NOT NULL,
  gate TEXT NOT NULL,
  status TEXT NOT NULL,
  data_classes TEXT NOT NULL DEFAULT '[]',
  confidence REAL DEFAULT 0.90,
  payload_json TEXT NOT NULL DEFAULT '{}',
  source_ref TEXT DEFAULT '',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts(
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
  step_id TEXT NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  name TEXT NOT NULL,
  redacted_payload_json TEXT NOT NULL,
  raw_payload_hash TEXT NOT NULL,
  metadata_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals(
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL,
  step_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  decision TEXT NOT NULL,
  diff_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agents(
  name TEXT PRIMARY KEY,
  role TEXT NOT NULL,
  version TEXT NOT NULL,
  tools_json TEXT NOT NULL,
  skills_json TEXT NOT NULL,
  gate_policy TEXT NOT NULL,
  memory_policy TEXT NOT NULL,
  output_schema_json TEXT NOT NULL,
  markdown TEXT NOT NULL,
  status TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories(
  id TEXT PRIMARY KEY,
  scope TEXT NOT NULL,
  scope_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  content TEXT NOT NULL,
  compress_after TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS traces(
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL,
  step_id TEXT,
  agent TEXT NOT NULL,
  tokens_in INTEGER NOT NULL,
  tokens_out INTEGER NOT NULL,
  tool_calls INTEGER NOT NULL,
  latency_ms INTEGER NOT NULL,
  result TEXT NOT NULL,
  created_at TEXT NOT NULL
);
"""

AGENT_MARKDOWN: Dict[str, str] = {
    "orchestrator": """---
name: orchestrator
role: Draft editable step graphs and route each step to a specialist agent.
inputs: [intent, user_context, attachments]
outputs: [plan_graph, risk_flags, gates]
tools: [mem0.search, policy.evaluate, temporal.compile]
skills: [workflow-planning, compliance-routing]
gate: plan_approval
rbac: {promote: [ai_ops]}
---
## When to use
Use for every new request. Decide but do not commit external writes.

## Output rules
Always mark modify/delete actions as permanently gated. Never invent missing source data.
""",
    "form-filler": """---
name: form-filler
role: Prepare structured records from context and extracted documents.
inputs: [intent, context, attachments]
outputs: [draft_record, confidence, sources]
tools: [nango.proxy, mem0.search]
skills: [hyper-extract, record-normalization]
optimizer: gepa
gate: human_validate
rbac: {reveal_spi: [vendor_admin, compliance]}
---
## Output rules
Never invent a Tax ID. Mark low-confidence fields for human review.
""",
    "extractor": """---
name: extractor
role: Extract typed fields with citations from uploaded documents.
inputs: [document_ref, workflow]
outputs: [fields, citations, confidence]
tools: [hyper-extract.local, monkeyocr.local]
skills: [document-intake]
gate: none
---
## Output rules
Preserve citations. Redact SPI in summaries.
""",
    "db-updater": """---
name: db-updater
role: Write approved payloads to systems of record through brokered tools.
inputs: [approved_payload, target_system]
outputs: [write_receipt, target_record_id]
tools: [nango.proxy]
skills: [safe-system-write]
gate: permanent_human_validate
---
## Output rules
Only execute after an approval record exists for the exact payload hash.
""",
    "approver": """---
name: approver
role: Route sensitive steps to the right human approver and collect evidence.
inputs: [step, policy_decision, actor]
outputs: [approval_ticket, maker_checker_state]
tools: [policy.evaluate, audit.append]
skills: [maker-checker]
gate: compliance_cosign
---
## Output rules
Create immutable evidence for every approve, reject, override, and break-glass path.
""",
}


def extract_front_matter(markdown: str) -> Dict[str, str]:
    if not markdown.startswith("---"):
        return {}
    parts = markdown.split("---", 2)
    if len(parts) < 3:
        return {}
    out: Dict[str, str] = {}
    for line in parts[1].strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def init_db(seed: bool = False) -> None:
    with db() as conn:
        conn.executescript(SCHEMA)
        if seed:
            seed_db(conn)


def append_audit(conn: sqlite3.Connection, actor: str, action: str, payload: Any) -> Dict[str, Any]:
    prev = conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = prev["hash"] if prev else "genesis"
    body = {"prev_hash": prev_hash, "actor": actor, "action": action, "payload": payload, "created_at": now()}
    digest = hash_payload(body)
    conn.execute(
        "INSERT INTO audit_log(prev_hash, hash, actor, action, payload_json, created_at) VALUES(?,?,?,?,?,?)",
        (prev_hash, digest, actor, action, json.dumps(payload), body["created_at"]),
    )
    return {"hash": digest, **body}


def seed_db(conn: sqlite3.Connection) -> None:
    for table in ["traces", "settings", "memories", "agents", "audit_log", "approvals", "artifacts", "steps", "plans", "requests", "users"]:
        conn.execute(f"DELETE FROM {table}")
    users = [
        ("usr_jrivera", "Jordan Rivera", "regular_user", "Procurement", 0),
        ("usr_aiops", "AI Operations", "ai_ops", "Platform", 1),
        ("usr_comp", "Compliance Reviewer", "compliance", "Risk", 1),
        ("usr_admin", "Aegis Admin", "admin", "Platform", 1),
    ]
    conn.executemany("INSERT INTO users VALUES(?,?,?,?,?)", users)
    for name, markdown in AGENT_MARKDOWN.items():
        fm = extract_front_matter(markdown)
        conn.execute(
            "INSERT INTO agents VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                name,
                fm.get("role", name),
                "1.0.0",
                json.dumps([t.strip() for t in fm.get("tools", "[]").strip("[]").split(",") if t.strip()]),
                json.dumps([s.strip() for s in fm.get("skills", "[]").strip("[]").split(",") if s.strip()]),
                fm.get("gate", "human_validate"),
                "per-user, per-workflow, per-department; hot 90 days then compressed",
                json.dumps({"type": "object", "required": ["result", "confidence", "sources"]}),
                markdown,
                "production",
                now(),
            ),
        )
    conn.execute("INSERT INTO settings VALUES(?,?,?)", ("model_governance", json.dumps({"restricted_data": "on-prem", "approved_region": ["OpenAI", "Azure", "Bedrock", "Anthropic"], "international": "blocked_by_default"}), now()))
    conn.execute("INSERT INTO settings VALUES(?,?,?)", ("auto_commit", json.dumps({"threshold": "25 clean runs / 30 days", "eligible": ["create", "read", "notify"], "never": ["modify", "delete"], "demote_on_override": True}), now()))
    conn.execute("INSERT INTO settings VALUES(?,?,?)", ("retention", json.dumps({"hot_memory_days": 90, "audit": "statutory", "attachments": "policy-bound"}), now()))
    create_request(conn, "usr_jrivera", "Onboard vendor Acme Corp from this W-9 and notify procurement.", "procurement", seeded=True)
    create_request(conn, "usr_jrivera", "Prepare a Q3 access review exception report.", "access_review", seeded=True)
    append_audit(conn, "system", "seed.completed", {"requests": 2, "agents": len(AGENT_MARKDOWN)})


def workflow_template(prompt: str, workflow: str) -> Tuple[str, str, list[Dict[str, Any]]]:
    low = prompt.lower()
    if workflow == "claims" or "claim" in low:
        title = "Claims processing — exception packet"
        system = "Claims · Core Admin"
        steps = [
            ("Pull claimant and policy context", "orchestrator", "Claims KB", "read", "none", ["PHI", "PII"], 0.93),
            ("Extract claim fields and citations", "extractor", "Document store", "read", "none", ["PHI"], 0.91),
            ("Reconcile benefits and prior auth rules", "form-filler", "Claims engine", "review", "human_validate", ["PHI"], 0.87),
            ("Draft adjudication recommendation", "form-filler", "Claims engine", "create", "human_validate", ["PHI"], 0.85),
            ("Route exception packet for approval", "approver", "Workflow inbox", "notify", "maker_checker", ["PHI"], 0.95),
        ]
    elif workflow == "ad_campaign" or "campaign" in low or "ad" in low:
        title = "Digital ad campaign setup"
        system = "Ad Ops · Campaign Manager"
        steps = [
            ("Parse campaign brief", "extractor", "Brief store", "read", "none", [], 0.94),
            ("Draft audience and budget plan", "orchestrator", "Planning workspace", "create", "human_validate", [], 0.88),
            ("Prepare line-item payload", "form-filler", "Campaign Manager", "create", "human_validate", [], 0.90),
            ("Launch gated campaign changes", "db-updater", "Campaign Manager", "modify", "permanent_human_validate", [], 0.86),
            ("Notify account team", "approver", "Slack/Email", "notify", "auto_eligible", [], 0.97),
        ]
    elif workflow == "access_review" or "access" in low:
        title = "Q3 access review"
        system = "ITSM · Identity"
        steps = [
            ("Collect user access exports", "extractor", "Identity warehouse", "read", "none", ["PII"], 0.96),
            ("Detect stale or excessive grants", "reconciler", "Policy KB", "review", "human_validate", ["PII"], 0.89),
            ("Draft exception report", "form-filler", "Audit workspace", "create", "human_validate", ["PII"], 0.92),
            ("Route manager attestations", "approver", "ITSM", "notify", "maker_checker", ["PII"], 0.94),
        ]
    else:
        title = "Vendor onboarding — Acme Corp"
        system = "ERP · Vendors"
        steps = [
            ("Pull vendor context and policy", "orchestrator", "Procurement KB", "read", "none", ["PII"], 0.96),
            ("Extract W-9 fields with citations", "extractor", "Document store", "read", "none", ["SPI"], 0.94),
            ("Draft vendor record", "form-filler", "ERP · Vendors", "create", "human_validate", ["SPI"], 0.91),
            ("Verify and write vendor record", "db-updater", "ERP · Vendors", "modify", "permanent_human_validate", ["SPI"], 0.94),
            ("Generate vendor agreement PDF", "form-filler", "Document store", "create", "human_validate", ["PII"], 0.89),
            ("Notify procurement", "approver", "Teams/Email", "notify", "auto_eligible", [], 0.98),
        ]
    out = []
    for idx, (name, agent, target, action, gate, data_classes, confidence) in enumerate(steps, 1):
        out.append({
            "position": idx,
            "title": name,
            "assigned_agent": agent,
            "target_system": target,
            "action_class": action,
            "gate": gate,
            "data_classes": data_classes,
            "confidence": confidence,
            "status": "queued",
        })
    return title, system, out


def create_request(conn: sqlite3.Connection, owner_id: str, prompt: str, workflow: str = "procurement", seeded: bool = False) -> Dict[str, Any]:
    title, system, steps = workflow_template(prompt, workflow)
    rid = "req_acme" if seeded and "vendor" in title.lower() else new_id("req")
    if seeded and workflow == "access_review":
        rid = "req_access"
    conn.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?)", (rid, title, prompt, owner_id, workflow, "plan_review", now(), system, "SOX-ready"))
    plan_id = new_id("plan")
    graph = {"nodes": [{"title": s["title"], "agent": s["assigned_agent"], "gate": s["gate"]} for s in steps]}
    conn.execute("INSERT INTO plans VALUES(?,?,?,?,?,?,?)", (plan_id, rid, 1, 0, json.dumps(graph), owner_id, now()))
    for s in steps:
        sid = f"{rid}_step_{s['position']:02d}"
        payload = {
            "legal_name": "Acme Corp." if "vendor" in title.lower() else title,
            "tax_id": "12-3456789" if "SPI" in s["data_classes"] else None,
            "target_system": s["target_system"],
            "source": "seeded-demo" if seeded else "user-request",
            "draft": True,
        }
        conn.execute(
            "INSERT INTO steps VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, rid, s["position"], s["title"], s["assigned_agent"], s["target_system"], s["action_class"], s["gate"], s["status"], json.dumps(s["data_classes"]), s["confidence"], json.dumps(payload), "W-9.pdf · p1" if "W-9" in prompt else "", now()),
        )
    # First seeded request has first three steps complete and fourth at gate.
    if seeded and rid == "req_acme":
        for pos in [1, 2, 3]:
            sid = f"{rid}_step_{pos:02d}"
            conn.execute("UPDATE steps SET status='done', updated_at=? WHERE id=?", (now(), sid))
            create_artifact(conn, rid, sid, actor="system")
        conn.execute("UPDATE steps SET status='awaiting_user_validation', updated_at=? WHERE id=?", (now(), f"{rid}_step_04"))
        conn.execute("UPDATE requests SET status='executing' WHERE id=?", (rid,))
    append_audit(conn, owner_id, "request.created", {"request_id": rid, "workflow": workflow, "seeded": seeded})
    return get_request(conn, rid) or {}


def create_artifact(conn: sqlite3.Connection, request_id: str, step_id: str, actor: str) -> Dict[str, Any]:
    step = conn.execute("SELECT * FROM steps WHERE id=?", (step_id,)).fetchone()
    if not step:
        raise ValueError("step not found")
    payload = parse_json_field(step["payload_json"], {})
    redacted = {k: (redact_sensitive(str(v)) if v is not None else v) for k, v in payload.items()}
    artifact = {
        "id": new_id("art"),
        "request_id": request_id,
        "step_id": step_id,
        "type": "draft_payload" if step["action_class"] in {"create", "modify"} else "evidence",
        "name": f"{step['assigned_agent']}.{step['position']}.json",
        "redacted_payload_json": json.dumps(redacted),
        "raw_payload_hash": hash_payload(payload),
        "metadata_json": json.dumps({"agent": step["assigned_agent"], "confidence": step["confidence"], "source": step["source_ref"], "target_system": step["target_system"]}),
        "created_at": now(),
    }
    conn.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?)", tuple(artifact.values()))
    conn.execute("INSERT INTO traces VALUES(?,?,?,?,?,?,?,?,?,?)", (new_id("trc"), request_id, step_id, step["assigned_agent"], 1200 + step["position"] * 80, 300 + step["position"] * 20, 2, 620 + step["position"] * 33, "ok", now()))
    append_audit(conn, actor, "artifact.created", {"artifact_id": artifact["id"], "step_id": step_id, "payload_hash": artifact["raw_payload_hash"]})
    return artifact


def get_request(conn: sqlite3.Connection, rid: str) -> Dict[str, Any] | None:
    req = row_to_dict(conn.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone())
    if not req:
        return None
    plan = row_to_dict(conn.execute("SELECT * FROM plans WHERE request_id=?", (rid,)).fetchone())
    if plan:
        plan["graph_json"] = parse_json_field(plan["graph_json"], {})
    steps = rows_to_dicts(conn.execute("SELECT * FROM steps WHERE request_id=? ORDER BY position", (rid,)).fetchall())
    for s in steps:
        s["data_classes"] = parse_json_field(s["data_classes"], [])
        s["payload_json"] = parse_json_field(s["payload_json"], {})
    artifacts = rows_to_dicts(conn.execute("SELECT * FROM artifacts WHERE request_id=? ORDER BY created_at DESC", (rid,)).fetchall())
    for a in artifacts:
        a["redacted_payload_json"] = parse_json_field(a["redacted_payload_json"], {})
        a["metadata_json"] = parse_json_field(a["metadata_json"], {})
    approvals = rows_to_dicts(conn.execute("SELECT * FROM approvals WHERE request_id=? ORDER BY created_at DESC", (rid,)).fetchall())
    for ap in approvals:
        ap["diff_json"] = parse_json_field(ap["diff_json"], {})
    req["plan"] = plan
    req["steps"] = steps
    req["artifacts"] = artifacts
    req["approvals"] = approvals
    return req


def approve_step(conn: sqlite3.Connection, step_id: str, user_id: str, decision: str = "approved", diff: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    step = conn.execute("SELECT * FROM steps WHERE id=?", (step_id,)).fetchone()
    if not step:
        raise KeyError("step not found")
    if decision not in {"approved", "rejected", "override"}:
        raise ValueError("invalid decision")
    diff = diff or {}
    if decision == "override":
        payload = parse_json_field(step["payload_json"], {})
        payload.update(diff.get("payload", {}))
        conn.execute("UPDATE steps SET payload_json=?, status='awaiting_user_validation', updated_at=? WHERE id=?", (json.dumps(payload), now(), step_id))
    elif decision == "rejected":
        conn.execute("UPDATE steps SET status='blocked', updated_at=? WHERE id=?", (now(), step_id))
    else:
        conn.execute("UPDATE steps SET status='done', updated_at=? WHERE id=?", (now(), step_id))
        create_artifact(conn, step["request_id"], step_id, actor=user_id)
        next_step = conn.execute("SELECT id FROM steps WHERE request_id=? AND position>? ORDER BY position LIMIT 1", (step["request_id"], step["position"])).fetchone()
        if next_step:
            ns = conn.execute("SELECT * FROM steps WHERE id=?", (next_step["id"],)).fetchone()
            next_status = "awaiting_user_validation" if ns["gate"] != "none" else "running"
            conn.execute("UPDATE steps SET status=?, updated_at=? WHERE id=?", (next_status, now(), ns["id"]))
        else:
            conn.execute("UPDATE requests SET status='completed' WHERE id=?", (step["request_id"],))
    approval = (new_id("apr"), step["request_id"], step_id, user_id, decision, json.dumps(diff), now())
    conn.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?)", approval)
    append_audit(conn, user_id, f"step.{decision}", {"step_id": step_id, "diff": diff})
    return get_request(conn, step["request_id"]) or {}


def metrics(conn: sqlite3.Connection) -> Dict[str, Any]:
    counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, count(*) n FROM requests GROUP BY status")}
    step_counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, count(*) n FROM steps GROUP BY status")}
    trace = row_to_dict(conn.execute("SELECT count(*) traces, sum(tokens_in) tokens_in, sum(tokens_out) tokens_out, avg(latency_ms) avg_latency FROM traces").fetchone())
    approvals = row_to_dict(conn.execute("SELECT count(*) approvals FROM approvals").fetchone())
    agents = rows_to_dicts(conn.execute("SELECT assigned_agent agent, count(*) steps, avg(confidence) avg_confidence FROM steps GROUP BY assigned_agent").fetchall())
    return {"requests": counts, "steps": step_counts, "trace": trace, "approvals": approvals, "agents": agents}


def bootstrap(conn: sqlite3.Connection) -> Dict[str, Any]:
    agents = rows_to_dicts(conn.execute("SELECT * FROM agents ORDER BY name").fetchall())
    for a in agents:
        a["tools_json"] = parse_json_field(a["tools_json"], [])
        a["skills_json"] = parse_json_field(a["skills_json"], [])
        a["output_schema_json"] = parse_json_field(a["output_schema_json"], {})
    settings = {r["key"]: parse_json_field(r["value_json"], {}) for r in conn.execute("SELECT * FROM settings")}
    return {
        "users": rows_to_dicts(conn.execute("SELECT * FROM users ORDER BY name").fetchall()),
        "requests": rows_to_dicts(conn.execute("SELECT * FROM requests ORDER BY opened_at DESC").fetchall()),
        "agents": agents,
        "settings": settings,
        "metrics": metrics(conn),
    }


@dataclass
class ApiError(Exception):
    status: int
    message: str


class AegisHandler(SimpleHTTPRequestHandler):
    server_version = "AegisMVP/1.0"

    def translate_path(self, path: str) -> str:
        parsed = urlparse(path)
        clean = parsed.path
        if clean == "/":
            clean = "/index.html"
        return str((WEB_ROOT / clean.lstrip("/")).resolve())

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PATCH,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-User-Id")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.end_headers()

    def send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if not length:
            return {}
        raw = self.rfile.read(length).decode()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise ApiError(400, "invalid JSON")

    def user_id(self) -> str:
        return self.headers.get("X-User-Id") or "usr_jrivera"

    def handle_api(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)
        try:
            with db() as conn:
                init_db(seed=False)
                if path == "/api/health" and method == "GET":
                    self.send_json({"ok": True, "service": "aegis", "time": now(), "db": str(DB_PATH)})
                    return
                if path == "/api/seed" and method == "POST":
                    seed_db(conn)
                    self.send_json({"ok": True, "bootstrap": bootstrap(conn)})
                    return
                if path == "/api/bootstrap" and method == "GET":
                    self.send_json(bootstrap(conn))
                    return
                if path == "/api/metrics" and method == "GET":
                    self.send_json(metrics(conn))
                    return
                if path == "/api/audit" and method == "GET":
                    rows = rows_to_dicts(conn.execute("SELECT * FROM audit_log ORDER BY seq DESC LIMIT 100").fetchall())
                    for r in rows:
                        r["payload_json"] = parse_json_field(r["payload_json"], {})
                    self.send_json(rows)
                    return
                if path == "/api/memories" and method == "GET":
                    self.send_json(rows_to_dicts(conn.execute("SELECT * FROM memories ORDER BY created_at DESC").fetchall()))
                    return
                if path == "/api/requests" and method == "GET":
                    self.send_json(rows_to_dicts(conn.execute("SELECT * FROM requests ORDER BY opened_at DESC").fetchall()))
                    return
                if path == "/api/requests" and method == "POST":
                    body = self.read_json()
                    prompt = body.get("prompt", "").strip()
                    if not prompt:
                        raise ApiError(400, "prompt is required")
                    req = create_request(conn, self.user_id(), prompt, body.get("workflow", "procurement"), seeded=False)
                    self.send_json(req, 201)
                    return
                m = re.match(r"^/api/requests/([^/]+)$", path)
                if m and method == "GET":
                    req = get_request(conn, m.group(1))
                    if not req:
                        raise ApiError(404, "request not found")
                    self.send_json(req)
                    return
                m = re.match(r"^/api/steps/([^/]+)/approve$", path)
                if m and method == "POST":
                    body = self.read_json()
                    self.send_json(approve_step(conn, m.group(1), self.user_id(), body.get("decision", "approved"), body.get("diff")))
                    return
                m = re.match(r"^/api/steps/([^/]+)$", path)
                if m and method == "PATCH":
                    body = self.read_json()
                    step = conn.execute("SELECT * FROM steps WHERE id=?", (m.group(1),)).fetchone()
                    if not step:
                        raise ApiError(404, "step not found")
                    allowed = {"title", "assigned_agent", "target_system", "gate"}
                    for key, value in body.items():
                        if key in allowed:
                            conn.execute(f"UPDATE steps SET {key}=?, updated_at=? WHERE id=?", (value, now(), m.group(1)))
                    append_audit(conn, self.user_id(), "step.edited", {"step_id": m.group(1), "changes": body})
                    self.send_json(get_request(conn, step["request_id"]))
                    return
                if path == "/api/agents" and method == "GET":
                    self.send_json(bootstrap(conn)["agents"])
                    return
                if path == "/api/agents" and method == "POST":
                    body = self.read_json()
                    name = re.sub(r"[^a-z0-9_-]", "-", body.get("name", "").lower()).strip("-")
                    if not name:
                        raise ApiError(400, "agent name is required")
                    markdown = body.get("markdown") or f"---\nname: {name}\nrole: {body.get('role','Custom agent')}\n---\n"
                    fm = extract_front_matter(markdown)
                    conn.execute("REPLACE INTO agents VALUES(?,?,?,?,?,?,?,?,?,?,?)", (name, fm.get("role", body.get("role", "Custom agent")), body.get("version", "0.1.0"), json.dumps(body.get("tools", [])), json.dumps(body.get("skills", [])), body.get("gate_policy", fm.get("gate", "human_validate")), body.get("memory_policy", "workflow"), json.dumps(body.get("output_schema", {})), markdown, "draft", now()))
                    append_audit(conn, self.user_id(), "agent.upserted", {"agent": name})
                    self.send_json(row_to_dict(conn.execute("SELECT * FROM agents WHERE name=?", (name,)).fetchone()), 201)
                    return
                if path == "/api/settings" and method == "GET":
                    self.send_json(bootstrap(conn)["settings"])
                    return
                raise ApiError(404, f"no route for {method} {path}")
        except ApiError as e:
            self.send_json({"error": e.message}, e.status)
        except KeyError as e:
            self.send_json({"error": str(e)}, 404)
        except Exception as e:
            self.send_json({"error": type(e).__name__, "message": str(e)}, 500)

    def do_GET(self) -> None:
        if self.path.startswith("/api/"):
            self.handle_api("GET")
        else:
            super().do_GET()

    def do_POST(self) -> None:
        if self.path.startswith("/api/"):
            self.handle_api("POST")
        else:
            self.send_error(405)

    def do_PATCH(self) -> None:
        if self.path.startswith("/api/"):
            self.handle_api("PATCH")
        else:
            self.send_error(405)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--seed", action="store_true")
    args = parser.parse_args()
    init_db(seed=args.seed or not DB_PATH.exists())
    server = ThreadingHTTPServer((args.host, args.port), AegisHandler)
    print(f"Aegis listening on http://{args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
