"""The HR pack's self-service tools: leave balance, latest payslip, applying for leave and raising an HR ticket.

The model only chooses a tool and its arguments. The employee is never an argument: it comes from the signed-in
request. See docs/DECISIONS.md, D62.
"""
from datetime import date

from pydantic import BaseModel, Field

from app.agent.tools import NoArguments, ToolContext, ToolSpec
from domains.hr.hrms import MockHRMS


class ApplyForLeave(BaseModel):
    leave_type: str = Field(description="One of: earned, sick, casual")
    start_date: date = Field(description="The first day of leave, as YYYY-MM-DD")
    end_date: date = Field(description="The last day of leave, as YYYY-MM-DD")
    reason: str = Field(default="", max_length=500, description="The reason, if the employee gave one")


class RaiseTicket(BaseModel):
    subject: str = Field(min_length=3, max_length=120, description="A short title for the request")
    description: str = Field(min_length=3, max_length=2000, description="What the employee needs")


def make_backend(engine, tenant_id: str) -> MockHRMS:
    """The system the tools act on, for one organisation."""
    return MockHRMS(engine, tenant_id)


def run_leave_balance(hrms: MockHRMS, context: ToolContext, args: BaseModel, key: str) -> dict:
    return hrms.leave_balance(context.user_id)


def report_leave_balance(result: dict, args: BaseModel) -> str:
    return (f"Your leave balance: {result['earned']} earned, {result['sick']} sick and {result['casual']} casual days."
            " This is from the mock HR system.")


def run_payslip(hrms: MockHRMS, context: ToolContext, args: BaseModel, key: str) -> dict:
    return hrms.latest_payslip(context.user_id)


def report_payslip(result: dict, args: BaseModel) -> str:
    return (f"Your {result['month']} payslip: gross Rs. {result['gross']:,}, deductions Rs. {result['deductions']:,}, "
            f"net Rs. {result['net']:,}, credited on {result['credited_on']}. This is from the mock HR system.")


def check_leave(hrms: MockHRMS, context: ToolContext, args: BaseModel) -> None:
    assert isinstance(args, ApplyForLeave)
    hrms.check_leave(context.user_id, args.leave_type, args.start_date, args.end_date, context.today)


def run_apply_for_leave(hrms: MockHRMS, context: ToolContext, args: BaseModel, key: str) -> dict:
    assert isinstance(args, ApplyForLeave)
    return hrms.apply_for_leave(context.user_id, args.leave_type, args.start_date, args.end_date, args.reason,
                                key, context.today)


def describe_leave(args: BaseModel) -> str:
    assert isinstance(args, ApplyForLeave)
    return f"apply for {args.leave_type} leave from {args.start_date} to {args.end_date}"


def report_leave(result: dict, args: BaseModel) -> str:
    assert isinstance(args, ApplyForLeave)
    days = f"{result['days']} working day{'s' if result['days'] != 1 else ''}"
    return (f"Your {args.leave_type} leave from {args.start_date} to {args.end_date} ({days}) "
            f"has been submitted as request {result['request_id']}. This is in the mock HR system.")


def run_ticket(hrms: MockHRMS, context: ToolContext, args: BaseModel, key: str) -> dict:
    assert isinstance(args, RaiseTicket)
    return hrms.raise_ticket(context.user_id, args.subject, args.description, key)


def report_ticket(result: dict, args: BaseModel) -> str:
    assert isinstance(args, RaiseTicket)
    return f"I've raised HR ticket {result['ticket_id']}: {args.subject}. This is in the mock HR system."


TOOLS = {
    "get_leave_balance": ToolSpec(
        "get_leave_balance", "Get the signed-in employee's remaining leave days.", NoArguments, False,
        run_leave_balance, lambda args: "check your leave balance", report_leave_balance,
        status="Checking leave balance"),
    "get_latest_payslip": ToolSpec(
        "get_latest_payslip", "Get a summary of the signed-in employee's latest payslip.", NoArguments, False,
        run_payslip, lambda args: "check your latest payslip", report_payslip, status="Checking your payslip"),
    "apply_for_leave": ToolSpec(
        "apply_for_leave", "Apply for leave for the signed-in employee. The employee must approve it first.",
        ApplyForLeave, True, run_apply_for_leave, describe_leave, report_leave, changes_records=True,
        check=check_leave, missing_details="I need a few more details to do that. Which dates and type of leave?",
        status="Submitting your leave request"),
    "raise_hr_ticket": ToolSpec(
        "raise_hr_ticket", "Raise a ticket with the HR team for the signed-in employee.", RaiseTicket, False,
        run_ticket, lambda args: "raise an HR ticket", report_ticket, changes_records=True,
        status="Raising your HR ticket"),
}
