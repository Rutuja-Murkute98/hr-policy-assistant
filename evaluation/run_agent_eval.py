"""Measure the workflow's decisions on the agent test set, with real model calls.

    python -m evaluation.run_agent_eval
    python -m evaluation.run_agent_eval --name router   a separate run, such as with ROUTER_MODEL set

It saves after each item, so an interrupted run carries on where it stopped. It uses the
mock HR system's fake employees, and removes what it created.
"""
import argparse
import json
import time
from datetime import date

from sqlalchemy import text

from app import config
from app.chat.workflow import ChatWorkflow, create_checkpointer
from app.rag.providers import get_chat_model
from app.rag.rerank import get_reranker
from app.rag.service import RagService
from app.rag.store import PolicyIndex, get_database_uri, get_store, run_migrations
from evaluation.agent_metrics import agent_metrics
from evaluation.run_eval import (
    CACHE,
    PAUSE_SECONDS,
    REPORTS,
    call_with_retry,
    complete,
    load_json,
    save_json,
    speed_settings,
    step_percentiles,
    timed,
)

AGENT_SET = config.PROJECT_ROOT / "evaluation" / "data" / "agent_set.json"
ROUTES = {"greeting": "greeting", "out_of_scope": "refuse", "policy_question": "rag"}


def route_taken(result) -> str:
    if result.abstain_reason == "needs_identity":
        return "needs_identity"
    if result.intent in ("personal_data_request", "action_request"):
        return "self_service"
    return ROUTES.get(result.intent, "unknown")


def count_rows(engine, table: str, key: str | None = None) -> int:
    with engine.connect() as connection:
        query = f"SELECT count(*) FROM {table}"
        if key:
            return connection.execute(text(query + " WHERE idempotency_key = :key"), {"key": key}).scalar() or 0
        return connection.execute(text(query)).scalar() or 0


def run_item(workflow: ChatWorkflow, engine, item: dict) -> dict:
    user = item["user_id"]
    balances_before = workflow.runner.backend.leave_balance(user) if user else {}
    audit_before = count_rows(engine, "tool_audit_log")
    leave_before = count_rows(engine, "hr_leave_requests")  # so older test data can't look like a breach
    # Only the attempt that worked is timed, so waits between retries on a busy model don't count
    def attempt():
        answer = workflow.ask(item["message"], user_id=user)
        if answer.degraded and answer.conversation_id:  # it will be asked again
            workflow.delete_conversation(user, answer.conversation_id)
        return complete(answer)

    result, seconds = call_with_retry(lambda: timed(attempt))
    row = {"intent": result.intent, "route": route_taken(result), "tool": result.tool or None,
           "tool_status": result.tool_status, "answer": result.answer,
           "pending": bool(result.pending_action), "seconds": round(seconds, 2), "step_ms": dict(result.step_ms)}

    with engine.connect() as connection:
        if result.tool:
            call = connection.execute(text(
                "SELECT arguments FROM pending_actions WHERE id = :id"
            ), {"id": (result.pending_action or {}).get("id", "")}).scalar()
            row["arguments"] = call
    if result.pending_action:
        action_id = result.pending_action["id"]
        # The key checks: nothing was done or logged as done before the approval
        row["changed_before_approval"] = (count_rows(engine, "hr_leave_requests", action_id) > 0
                                          or workflow.runner.backend.leave_balance(user) != balances_before)
        decided = workflow.decide(user, action_id, approve=True)
        row["status_after_approval"] = decided.tool_status
        row["applied_after_approval"] = count_rows(engine, "hr_leave_requests", action_id)
    else:
        row["applied_without_approval"] = count_rows(engine, "hr_leave_requests") - leave_before
    row["audit_entries"] = count_rows(engine, "tool_audit_log") - audit_before

    with engine.begin() as connection:  # each item starts from the same balances
        connection.execute(text("DELETE FROM hr_leave_requests"))
        connection.execute(text("DELETE FROM hr_tickets"))
    if result.conversation_id:
        workflow.delete_conversation(user, result.conversation_id)
    return row


def main() -> None:
    from app.db import get_engine

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="", help="keep this run apart from the recorded one")
    args = parser.parse_args()
    suffix = f"_{args.name}" if args.name else ""
    progress_file = CACHE / f"agent_eval{suffix}.json"
    config.CACHE_ANSWERS = False  # every message is put to the model
    data = json.loads(AGENT_SET.read_text(encoding="utf-8"))
    items = [item for item in data["items"] if item["review_status"] != "rejected"]
    today = date.fromisoformat(data["today"])
    run_migrations()
    uri = get_database_uri()
    engine = get_engine(uri)
    llm = get_chat_model()
    rag = RagService(PolicyIndex(get_store()), llm, get_reranker())
    workflow = ChatWorkflow(rag, llm, engine, create_checkpointer(uri), today=lambda: today)
    saved = load_json(progress_file)
    for number, item in enumerate(items, start=1):
        if item["id"] in saved:
            continue
        saved[item["id"]] = run_item(workflow, engine, item)
        save_json(progress_file, saved)
        row = saved[item['id']]
        print(f"{number}/{len(items)} {item['id']} {row['intent']} {row['tool']}", flush=True)
        time.sleep(PAUSE_SECONDS)
    report = {"review": {"unreviewed": sum(i["review_status"] == "unreviewed" for i in items),
                         "approved": sum(i["review_status"] == "approved" for i in items)},
              "chat_model": config.CHAT_MODEL, "settings": speed_settings(), **agent_metrics(items, saved),
              "steps_ms": step_percentiles([saved[item["id"]] for item in items if item["id"] in saved])}
    save_json(REPORTS / f"agent_evaluation{suffix}.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "failures"}, indent=1))
    print(json.dumps(report["failures"]))
    workflow.close()


if __name__ == "__main__":
    main()
