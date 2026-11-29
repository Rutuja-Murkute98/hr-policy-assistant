"""Stage D: the strict prompt. Refusing beats inventing a rule. Its wording is the domain pack's (D62)."""
from langchain_core.documents import Document
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.chat.persona import Persona
from app.config import Tenant, tenant
from app.organisation.domain import pack_of
from app.organisation.org_settings import setting
from app.safety.guards import fence_excerpt


def own_wording(profile: Tenant) -> str:
    """The organisation's refusal wording, if it set one. {contact_email} and {company_name} are filled in.

    Wording saved before D62 says {hr_email}, which is filled in the same way.
    """
    wording = setting(profile, "refusal_wording")
    if not wording:
        return ""
    return (wording.replace("{contact_email}", profile.contact_email).replace("{hr_email}", profile.contact_email)
            .replace("{company_name}", profile.company_name))


def fallback_answer(profile: Tenant = tenant) -> str:
    return own_wording(profile) or pack_of(profile).say("fallback", profile)


def greeting_answer(profile: Tenant = tenant) -> str:
    return pack_of(profile).say("greeting", profile)


FALLBACK_ANSWER = fallback_answer()
GREETING_ANSWER = greeting_answer()

# Rule 7 for each answer length. "normal" is the wording every evaluation so far used.
LENGTH_RULES = {
    "short": "Answer in one to three short sentences, with only what the question needs.",
    "normal": "Be short and direct.",
    "detailed": "Answer fully, with each step, condition and exception the excerpts give, but nothing they don't.",
}
TONE_RULES = {
    "neutral": "",
    "friendly": " Write warmly, as a helpful colleague would.",
    "formal": " Write in a formal, professional tone.",
}


def system_prompt(profile: Tenant = tenant) -> str:
    style = (LENGTH_RULES[setting(profile, "answer_length")] + TONE_RULES[setting(profile, "tone")]
             + " Don't start with phrases like \"Based on the context\".")
    return pack_of(profile).prompt("answer").format(legal_name=profile.legal_name, style=style)


SYSTEM_PROMPT = system_prompt()

class StructuredAnswer(BaseModel):
    """The answer to a question, with the numbers of the excerpts it used."""

    answered: bool = Field(description="False if the excerpts don't contain the answer")
    answer: str = Field(default="", description="The answer, with excerpt numbers in square brackets")
    cited_chunk_ids: list[str] = Field(default_factory=list, description="The numbers of the excerpts used")


def version_note(chunk: Document) -> str:
    """Mark an old version, so the model can't mistake it for the current rule."""
    if chunk.metadata.get("is_current") != "false":
        return ""
    return (f"(superseded: version {chunk.metadata.get('version_number')}, "
            f"replaced on {chunk.metadata.get('superseded_on')}) ")


def audience_note(chunk: Document) -> str:
    """Say who a section is for, if search found it's limited to some employees."""
    applies_to = chunk.metadata.get("applies_to")
    return f"(applies to: {applies_to}) " if applies_to else ""


def build_messages(question: str, chunks: list[Document], profile: Tenant = tenant,
                   persona: Persona | None = None) -> list[BaseMessage]:
    """Combine the retrieved chunks and the question into the messages for the LLM.

    With the asker's details, the prompt says who they are and asks for the rule that fits them. Without
    them, it's exactly as it always was.
    """
    # Each excerpt is fenced, and can't close its own fence, so its text can't pose as instructions
    context = "\n\n".join(
        f"<excerpt>\n[{number}] {version_note(chunk)}{audience_note(chunk)}{fence_excerpt(chunk.page_content)}"
        "\n</excerpt>" for number, chunk in enumerate(chunks, start=1))
    described = persona.describe() if persona is not None else ""
    system = system_prompt(profile) + (pack_of(profile).prompt("persona_rule") if described else "")
    asker = f"\n\nAbout the employee asking: {described}." if described else ""
    return [
        SystemMessage(content=system),
        HumanMessage(content=f"Policy excerpts:\n\n{context}{asker}\n\nQuestion: {question}"),
    ]


def build_rewrite_messages(question: str, history: list[dict], profile: Tenant = tenant) -> list[BaseMessage]:
    """Ask the LLM for a version of the question that doesn't depend on the chat."""
    chat = "\n".join(f"{turn['role']}: {turn['content']}" for turn in history)
    return [
        SystemMessage(content=pack_of(profile).prompt("rewrite")),
        HumanMessage(content=f"Chat so far:\n{chat}\n\nFollow-up question: {question}"),
    ]
