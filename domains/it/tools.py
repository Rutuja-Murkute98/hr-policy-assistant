"""The IT Support pack's one tool: raise a ticket with the IT Service Desk. See docs/DECISIONS.md, D62.

The person is never an argument: it comes from the signed-in request. A mock service desk stores the ticket, as the
HR pack's mock HR system does, so a real one, such as ServiceNow or Jira Service Management, can replace it.
"""
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import text

from app.agent.tools import ToolContext, ToolSpec
from app.chat.persona import Persona
from app.organisation.tenancy import TenantEngine, tenant_scoped

PREFIX = {"low": "REQ", "normal": "INC", "high": "INC"}


class RaiseItTicket(BaseModel):
    subject: str = Field(min_length=3, max_length=120, description="A short title for the problem or request")
    description: str = Field(min_length=3, max_length=2000, description="What's wrong, or what the person needs")
    urgency: Literal["low", "normal", "high"] = Field(
        default="normal", description="high only if the person can't work at all, low for a request that can wait")


class MockServiceDesk:
    """Stores tickets in it_tickets. A real service desk would replace this class."""

    def __init__(self, engine, tenant_id: str):
        self.engine: TenantEngine = tenant_scoped(engine, tenant_id)
        self.tenant_id = tenant_id

    def raise_ticket(self, user_id: str, subject: str, description: str, urgency: str, idempotency_key: str) -> dict:
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "INSERT INTO it_tickets (tenant_id, user_id, subject, description, urgency, idempotency_key) "
                "VALUES (:tenant_id, :user_id, :subject, :description, :urgency, :key) "
                "ON CONFLICT (tenant_id, idempotency_key) DO UPDATE SET subject = it_tickets.subject RETURNING id"
            ), {"tenant_id": self.tenant_id, "user_id": user_id, "subject": subject, "description": description,
                "urgency": urgency, "key": idempotency_key}).one()
        return {"ticket_id": f"{PREFIX[urgency]}{row.id:05d}"}

    def persona(self, user_id: str, today) -> Persona:
        """The service desk knows nothing that changes which guide applies, so every answer is the general one."""
        return Persona()


def make_backend(engine, tenant_id: str) -> MockServiceDesk:
    return MockServiceDesk(engine, tenant_id)


def run_ticket(desk: MockServiceDesk, context: ToolContext, args: BaseModel, key: str) -> dict:
    assert isinstance(args, RaiseItTicket)
    return desk.raise_ticket(context.user_id, args.subject, args.description, args.urgency, key)


def report_ticket(result: dict, args: BaseModel) -> str:
    assert isinstance(args, RaiseItTicket)
    return (f"I've raised ticket {result['ticket_id']} with the IT Service Desk: {args.subject}. "
            "You'll get an email with updates. This is in the mock service desk.")


TOOLS = {
    "raise_it_ticket": ToolSpec(
        "raise_it_ticket", "Raise a ticket with the IT Service Desk for the signed-in person.", RaiseItTicket, False,
        run_ticket, lambda args: "raise an IT ticket", report_ticket, changes_records=True,
        missing_details="I need a few more details to raise that ticket. What's the problem?",
        status="Raising your IT ticket"),
}
