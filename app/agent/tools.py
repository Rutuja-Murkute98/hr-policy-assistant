"""Running a domain pack's tools. The LLM only chooses a tool and its arguments; everything else is deterministic.

The person is never an argument. It always comes from the signed-in request, so the LLM
can't be talked into looking at someone else's record. The tools themselves are the pack's (D62).
"""
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, text

from app import config
from app.organisation.tenancy import TenantEngine, tenant_scoped
from app.safety.pii import mask_value


@dataclass
class ToolContext:
    tenant_id: str
    user_id: str
    conversation_id: str | None
    run_id: str
    today: date


class NoArguments(BaseModel):
    pass


class ToolRejected(Exception):
    """A business rule said no, so trying again won't help. The message is safe to show the person."""


class ToolUnavailable(Exception):
    """A temporary failure that's worth trying again."""


@dataclass
class ToolSpec:
    """One tool a domain pack offers. The run, check, describe and report functions are the pack's own."""

    name: str
    description: str
    arguments: type[BaseModel]
    requires_approval: bool
    run: Callable[[Any, ToolContext, BaseModel, str], dict]  # (backend, context, arguments, idempotency key)
    describe: Callable[[BaseModel], str]
    report: Callable[[dict, BaseModel], str]
    changes_records: bool = False
    check: Callable[[Any, ToolContext, BaseModel], None] | None = None  # raises ToolRejected before an approval
    missing_details: str = "I need a few more details to do that. Could you give them again?"
    status: str = "Working on it"  # shown while the tool runs


def langchain_tools(tools: dict[str, ToolSpec]) -> list[StructuredTool]:
    """Describe the tools for the LLM. It can only ask for them: this code is what runs them."""
    def never_called(**kwargs) -> None:
        raise RuntimeError("Tools run through ToolRunner, not through the LLM")

    return [StructuredTool.from_function(func=never_called, name=spec.name, description=spec.description,
                                         args_schema=spec.arguments) for spec in tools.values()]


@dataclass
class ToolOutcome:
    status: str  # success, rejected, invalid_arguments, unknown_tool, failed, blocked
    message: str


class ToolRunner:
    """Run tools with validation, retries with backoff, approval checks and an audit entry for every call."""

    def __init__(self, engine: Engine | TenantEngine, backend: Any, tools: dict[str, ToolSpec] | None = None,
                 unknown_tool: str = "I can't do that yet.",
                 unavailable: str = "That system isn't available right now. Please try again later.",
                 sleep: Callable[[float], None] = time.sleep):
        self.engine = engine
        self.backend = backend  # what the pack's tools act on, such as its records system
        self.tools = tools or {}
        self.unknown_tool = unknown_tool
        self.unavailable = unavailable
        self.sleep = sleep

    def _audit(self, context: ToolContext, tool: str, arguments: dict, status: str, attempts: int,
               approval_id: str | None, started: float) -> None:
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO tool_audit_log (tenant_id, user_id, conversation_id, run_id, tool, arguments, status, "
                "attempts, approval_id, duration_ms) VALUES (:tenant_id, :user_id, :conversation_id, :run_id, :tool, "
                "CAST(:arguments AS jsonb), :status, :attempts, :approval_id, :duration_ms)"
            ), {"tenant_id": context.tenant_id, "user_id": context.user_id, "conversation_id": context.conversation_id,
                "run_id": context.run_id, "tool": tool, "arguments": json.dumps(mask_value(arguments), default=str),
                "status": status, "attempts": attempts, "approval_id": approval_id,
                "duration_ms": int((time.perf_counter() - started) * 1000)})

    def _approved(self, context: ToolContext, approval_id: str | None) -> bool:
        """Read the decision from the database, so nothing but a recorded approval can allow the action."""
        if not approval_id:
            return False
        with self.engine.connect() as connection:
            status = connection.execute(text(
                "SELECT status FROM pending_actions WHERE id = :id AND tenant_id = :tenant_id AND user_id = :user_id"
            ), {"id": approval_id, "tenant_id": context.tenant_id, "user_id": context.user_id}).scalar()
        return status == "approved"

    def execute(self, context: ToolContext, tool: str, arguments: dict, approval_id: str | None = None) -> ToolOutcome:
        started = time.perf_counter()
        spec = self.tools.get(tool)
        if not spec:
            self._audit(context, tool, arguments, "unknown_tool", 0, approval_id, started)
            return ToolOutcome("unknown_tool", self.unknown_tool)
        try:
            args = spec.arguments(**arguments)
        except ValidationError:
            self._audit(context, tool, arguments, "invalid_arguments", 0, approval_id, started)
            return ToolOutcome("invalid_arguments", "I need a few more details to do that. Could you give them again?")
        if spec.requires_approval and not self._approved(context, approval_id):
            self._audit(context, tool, arguments, "blocked", 0, approval_id, started)
            return ToolOutcome("blocked", "That needs your approval first, so nothing was changed.")

        key = approval_id or f"{context.run_id}:{tool}"  # a retry can't repeat the change
        for attempt in range(1, config.TOOL_MAX_ATTEMPTS + 1):
            try:
                result = spec.run(self.backend, context, args, key)
            except ToolRejected as rejection:
                self._audit(context, tool, arguments, "rejected", attempt, approval_id, started)
                return ToolOutcome("rejected", str(rejection))
            except ToolUnavailable:
                if attempt < config.TOOL_MAX_ATTEMPTS:
                    self.sleep(config.TOOL_BACKOFF_SECONDS * 2 ** (attempt - 1))
                    continue
                self._audit(context, tool, arguments, "failed", attempt, approval_id, started)
                return ToolOutcome("failed", self.unavailable)
            self._audit(context, tool, arguments, "success", attempt, approval_id, started)
            return ToolOutcome("success", spec.report(result, args))
        raise AssertionError("unreachable")

    def prepare_approval(self, context: ToolContext, tool: str, arguments: dict) -> tuple[str, str]:
        """Check the request and record it as pending. Returns (action id, what will be done).

        Raises ValidationError or ToolRejected if it could never succeed, so nobody approves it for nothing.
        """
        spec = self.tools[tool]
        args = spec.arguments(**arguments)
        if spec.check:
            spec.check(self.backend, context, args)
        action_id = uuid.uuid4().hex
        summary = spec.describe(args)
        expires = datetime.now(UTC) + timedelta(hours=config.APPROVAL_EXPIRY_HOURS)
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO pending_actions (id, tenant_id, user_id, conversation_id, run_id, tool, arguments, "
                "summary, expires_at) VALUES (:id, :tenant_id, :user_id, :conversation_id, :run_id, :tool, "
                "CAST(:arguments AS jsonb), :summary, :expires)"
            ), {"id": action_id, "tenant_id": context.tenant_id, "user_id": context.user_id,
                "conversation_id": context.conversation_id, "run_id": context.run_id, "tool": tool,
                "arguments": json.dumps(arguments, default=str), "summary": summary, "expires": expires})
        return action_id, summary


class ActionNotFound(Exception):
    """The action doesn't exist or belongs to someone else. Callers can't tell which."""


class ActionNotPending(Exception):
    """The action was already decided, or it expired."""


class PendingActions:
    def __init__(self, engine: Engine | TenantEngine, tenant_id: str):
        self.engine = tenant_scoped(engine, tenant_id)
        self.tenant_id = tenant_id

    def list_pending(self, user_id: str) -> list[dict]:
        with self.engine.connect() as connection:
            rows = connection.execute(text(
                "SELECT id, tool, summary, expires_at FROM pending_actions WHERE tenant_id = :tenant_id "
                "AND user_id = :user_id AND status = 'pending' AND expires_at > now() ORDER BY created_at"
            ), {"tenant_id": self.tenant_id, "user_id": user_id}).all()
        return [{"id": row.id, "tool": row.tool, "summary": row.summary, "expires_at": row.expires_at.isoformat()}
                for row in rows]

    def decide(self, user_id: str, action_id: str, approve: bool) -> dict:
        """Record the decision once, atomically, so two clicks can't both act. Returns the action."""
        owner = {"id": action_id, "tenant_id": self.tenant_id, "user_id": user_id}
        status = "approved" if approve else "rejected"
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "UPDATE pending_actions SET status = :status, decided_at = now() WHERE id = :id "
                "AND tenant_id = :tenant_id AND user_id = :user_id AND status = 'pending' AND expires_at > now() "
                "RETURNING run_id, conversation_id, tool, arguments"
            ), {**owner, "status": status}).first()
            if row:
                return {"run_id": row.run_id, "conversation_id": row.conversation_id, "tool": row.tool,
                        "arguments": row.arguments, "status": status}
            exists = connection.execute(text(
                "SELECT 1 FROM pending_actions WHERE id = :id AND tenant_id = :tenant_id AND user_id = :user_id"
            ), owner).first()
        raise ActionNotPending(action_id) if exists else ActionNotFound(action_id)

    def expire_old(self) -> list[str]:
        """Mark passed deadlines as expired, and return their paused workflow runs."""
        with self.engine.begin() as connection:
            rows = connection.execute(text(
                "UPDATE pending_actions SET status = 'expired' WHERE tenant_id = :tenant_id "
                "AND status = 'pending' AND expires_at <= now() RETURNING run_id"
            ), {"tenant_id": self.tenant_id}).all()
        return [row.run_id for row in rows]

    def cancel_for_conversations(self, user_id: str, conversation_id: str | None = None) -> list[str]:
        """Cancel a deleted conversation's waiting actions, and return their paused workflow runs."""
        clause = "AND conversation_id = :conversation_id" if conversation_id else ""
        with self.engine.begin() as connection:
            rows = connection.execute(text(
                "UPDATE pending_actions SET status = 'cancelled' WHERE tenant_id = :tenant_id AND user_id = :user_id "
                f"AND status = 'pending' {clause} RETURNING run_id"
            ), {"tenant_id": self.tenant_id, "user_id": user_id, "conversation_id": conversation_id}).all()
        return [row.run_id for row in rows]
