"""Domain packs: what makes the bot serve one domain, and not another. See docs/DECISIONS.md, D62.

A pack is a folder in domains/ with a pack.toml, its prompts as text files, and its tools. Everything in app/ is shared
by every domain, and an organisation's profile names the pack it uses.
"""
import importlib
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app import config

DOMAINS_DIR = config.PROJECT_ROOT / "domains"
DEFAULT_DOMAIN = "hr"
PROMPTS = ("answer", "persona_rule", "rewrite", "understand", "retry", "tool", "tag", "category", "summary", "clash",
           "change")


class Wording(BaseModel):
    """Fixed replies, with {company_name}, {legal_name} and {contact_email} filled in from the organisation."""

    fallback: str = Field(min_length=1)        # the answer isn't in the documents
    greeting: str = Field(min_length=1)
    out_of_scope: str = Field(min_length=1)
    needs_identity: str = Field(min_length=1)  # a personal request from someone not identified
    clarify: str = Field(min_length=1)         # an action request missing what to do
    unknown_tool: str = "I can't do that yet."
    system_unavailable: str = "That system isn't available right now. Please try again later."


class DomainPack(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_-]+$")
    name: str = Field(min_length=1)
    description: str = ""
    folder: Path
    documents: Path
    evaluation: Path | None = None
    categories: list[str] = Field(default_factory=list)
    # Words that make a message likely to be about the person's own records, so it can't skip the model (D49)
    personal_words: list[str] = Field(default_factory=list)
    wording: Wording
    prompts: dict[str, str]

    def prompt(self, name: str) -> str:
        return self.prompts[name]

    def say(self, name: str, profile) -> str:
        """One of the pack's fixed replies, for this organisation."""
        return fill(getattr(self.wording, name), profile)


FILLED = {"{company_name}": "company_name", "{legal_name}": "legal_name", "{contact_email}": "contact_email"}


def fill(text: str, profile) -> str:
    """Put the organisation's details into a pack's wording. Only these three names are replaced."""
    for placeholder, field in FILLED.items():
        if placeholder in text:
            text = text.replace(placeholder, getattr(profile, field))
    return text


def read_prompt(path: Path) -> str:
    """A prompt file's text, with one final line break removed. A leading line break is kept, as it can matter."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return text[:-1] if text.endswith("\n") else text


@cache
def load_pack(domain_id: str = DEFAULT_DOMAIN) -> DomainPack:
    folder = DOMAINS_DIR / domain_id
    if not (folder / "pack.toml").is_file():
        raise ValueError(f"There's no domain pack called {domain_id!r} in {DOMAINS_DIR}")
    with (folder / "pack.toml").open("rb") as file:
        data = tomllib.load(file)
    if data.get("id") != domain_id:
        raise ValueError(f"{folder / 'pack.toml'} says its id is {data.get('id')!r}, not {domain_id!r}")
    missing = [name for name in PROMPTS if not (folder / "prompts" / f"{name}.txt").is_file()]
    if missing:
        raise ValueError(f"The {domain_id} pack has no prompt for: {', '.join(missing)}")
    evaluation, documents = data.pop("evaluation", None), data.pop("documents")
    return DomainPack(**data, folder=folder, documents=(folder / documents).resolve(),
                      evaluation=(folder / evaluation).resolve() if evaluation else None,
                      prompts={name: read_prompt(folder / "prompts" / f"{name}.txt") for name in PROMPTS})


def pack_of(profile) -> DomainPack:
    """The pack an organisation uses: the default unless its profile names another."""
    return load_pack(getattr(profile, "domain", None) or DEFAULT_DOMAIN)


@dataclass
class PackTools:
    specs: dict[str, Any]  # name -> app.agent.tools.ToolSpec
    make_backend: Callable[[Any, str], Any]  # (engine, organisation) -> what the tools act on


@cache
def tools_of(domain_id: str) -> PackTools | None:
    """A pack's tools, from its tools.py: a TOOLS dict and make_backend. None if it has none."""
    pack = load_pack(domain_id)
    if not (pack.folder / "tools.py").is_file():
        return None
    module = importlib.import_module(f"domains.{domain_id}.tools")
    return PackTools(specs=dict(module.TOOLS), make_backend=module.make_backend)


def available_domains() -> list[str]:
    return sorted(folder.name for folder in DOMAINS_DIR.iterdir() if (folder / "pack.toml").is_file())
