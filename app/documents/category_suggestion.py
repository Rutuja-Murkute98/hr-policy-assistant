"""Suggest which of an organisation's categories an uploaded policy belongs to.

An admin confirms the suggestion before anything is stored. See docs/DECISIONS.md, D53.
"""
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.organisation.domain import pack_of
from app.safety.guards import fence_excerpt

SAMPLE_CHARS = 4_000  # the title and opening sections say what a policy is about

class CategorySuggestion(BaseModel):
    """The category a policy document belongs to."""

    category: str = Field(description="One of the categories in the instructions, exactly as written")
    reason: str = Field(default="", description="One short sentence saying why")


def category_messages(markdown: str, categories: list[str], profile) -> list[BaseMessage]:
    rules = pack_of(profile).prompt("category").format(company_name=profile.company_name,
                                                        categories=", ".join(categories),
                                  default_category=profile.default_category)
    return [SystemMessage(content=rules),
            HumanMessage(content=f"<excerpt>\n{fence_excerpt(markdown[:SAMPLE_CHARS])}\n</excerpt>")]


def suggest_category(llm, markdown: str, categories: list[str], profile) -> dict:
    """Ask the model, and keep its answer only if it's one of the organisation's categories."""
    result = llm.with_structured_output(CategorySuggestion).invoke(category_messages(markdown, categories, profile))
    chosen = (result.category or "").strip().lower()
    if chosen not in categories:
        return {"category": profile.default_category, "suggested": False,
                "reason": "The model didn't pick one of your categories, so the default is shown."}
    return {"category": chosen, "suggested": True, "reason": " ".join((result.reason or "").split())[:300]}
