"""Domain packs: the HR pack's prompts are the ones the code had before the move, and a broken pack is refused. D62."""
import json
import re
from pathlib import Path

import pytest

from app.agent import prompts as agent_prompts
from app.config import tenant
from app.organisation import domain
from app.organisation.domain import available_domains, fill, load_pack, pack_of
from app.rag import prompt as answer_prompt

BEFORE = json.loads((Path(__file__).parent / "data" / "hr_prompts_before_packs.json").read_text(encoding="utf-8"))
RAW = {"answer": "answer_rules", "persona_rule": "persona_rule", "rewrite": "rewrite", "understand": "understand_rules",
       "retry": "retry", "tool": "tool", "tag": "tag_rules", "category": "category_rules", "summary": "summary",
       "clash": "clash_rules", "change": "change_rules"}


@pytest.mark.parametrize("name", RAW)
def test_each_hr_prompt_is_word_for_word_what_the_code_had(name):
    assert load_pack("hr").prompt(name) == BEFORE[RAW[name]]


def test_the_hr_prompts_and_replies_come_out_as_before():
    assert answer_prompt.system_prompt(tenant) == BEFORE["answer_default"]
    assert agent_prompts.understand_prompt(tenant) == BEFORE["understand_default"]
    assert answer_prompt.fallback_answer(tenant) == BEFORE["fallback"]
    assert answer_prompt.greeting_answer(tenant) == BEFORE["greeting"]
    assert agent_prompts.out_of_scope_answer(tenant) == BEFORE["out_of_scope"]
    assert agent_prompts.needs_identity_answer(tenant) == BEFORE["needs_identity"]
    assert agent_prompts.CLARIFY_ANSWER == BEFORE["clarify"]
    assert agent_prompts.CATEGORIES == BEFORE["categories"]


def test_the_rule_for_the_asker_still_starts_on_a_new_line():
    assert load_pack("hr").prompt("persona_rule").startswith("\n10. ")


def test_an_organisation_without_a_domain_uses_hr():
    assert pack_of(tenant).id == "hr"
    assert pack_of(object()).id == "hr"
    assert "hr" in available_domains()


def test_only_the_three_named_details_are_filled_in():
    class Profile:
        company_name, legal_name, contact_email = "Acme", "Acme Ltd", "help@acme.test"

    assert fill("{company_name} {legal_name} {contact_email} {other}", Profile()) == "Acme Acme Ltd help@acme.test {other}"


@pytest.fixture
def packs(tmp_path, monkeypatch):
    monkeypatch.setattr(domain, "DOMAINS_DIR", tmp_path)
    load_pack.cache_clear()
    yield tmp_path
    load_pack.cache_clear()


def write_pack(folder: Path, pack_id: str, prompts=domain.PROMPTS) -> None:
    (folder / "prompts").mkdir(parents=True)
    (folder / "pack.toml").write_text(
        f'id = "{pack_id}"\nname = "Test"\ndocuments = "docs"\n[wording]\nfallback = "a"\ngreeting = "b"\n'
        'out_of_scope = "c"\nneeds_identity = "d"\nclarify = "e"\n', encoding="utf-8")
    for name in prompts:
        (folder / "prompts" / f"{name}.txt").write_bytes(f"{name} rules\r\n".encode())


def test_a_pack_is_read_from_its_folder(packs):
    write_pack(packs / "it", "it")
    pack = load_pack("it")
    assert pack.prompt("answer") == "answer rules"  # Windows line endings and the last line break are dropped
    assert pack.documents == (packs / "it" / "docs").resolve() and pack.evaluation is None


def test_a_missing_pack_is_refused(packs):
    with pytest.raises(ValueError, match="no domain pack called 'it'"):
        load_pack("it")


def test_a_pack_whose_id_doesnt_match_its_folder_is_refused(packs):
    write_pack(packs / "it", "hr")
    with pytest.raises(ValueError, match="says its id is 'hr'"):
        load_pack("it")


def test_a_pack_missing_a_prompt_is_refused(packs):
    write_pack(packs / "it", "it", prompts=[name for name in domain.PROMPTS if name != "tool"])
    with pytest.raises(ValueError, match="no prompt for: tool"):
        load_pack("it")


def test_the_hr_packs_tools_are_the_four_it_always_had():
    tools = domain.tools_of("hr")
    assert tools is not None
    assert list(tools.specs) == ["get_leave_balance", "get_latest_payslip", "apply_for_leave", "raise_hr_ticket"]
    assert [name for name, spec in tools.specs.items() if spec.requires_approval] == ["apply_for_leave"]
    assert tools.specs["apply_for_leave"].check is not None
    assert load_pack("hr").wording.unknown_tool == "I can't do that yet. Please contact HR."


def test_a_pack_without_tools_offers_none(packs):
    write_pack(packs / "it", "it")
    domain.tools_of.cache_clear()
    assert domain.tools_of("it") is None
    domain.tools_of.cache_clear()


# What counts as HR wording: naming HR, its systems or its records. Words any workplace uses, such as employee,
# policy or probation, aren't HR's alone, and stay in the shared code. The old name hr_email is still read from tenant
# files and saved wording from before D62, so only the new name is checked.
HR_WORDING = re.compile(r"\bHR\b|\bHRMS\b|[Hh]uman [Rr]esources|payslip|[Pp]ayroll|hr_admin|leave balance|"
                        r"apply_for_leave|raise_hr_ticket|get_latest_payslip")


def test_nothing_in_the_shared_code_is_hr_wording():
    app_folder = Path(__file__).parents[2] / "app"
    found = [f"{path.relative_to(app_folder.parent)}:{number}: {line.strip()}"
             for path in sorted(app_folder.rglob("*.py"))
             for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
             if HR_WORDING.search(line)]
    assert found == []


def test_the_hr_quick_check_is_the_pattern_it_always_was():
    from app.agent.graph import needs_model_pattern

    before = (r"\b(?:my|me|mine|myself|i['’](?:m|d|ve|ll)|am i|did i|do i have|have i|i (?:need|want|would|have|got)|"
              r"apply|book|raise|ticket|log|open|create|submit|cancel|approve|take|put in|show|check|"
              r"payslip|salary slip|balance|left|remaining|e\d{3,}|"
              r"used to|was|were|previous|previously|earlier|before the|old|older|former|until|in (?:19|20)\d\d|"
              r"ignore|pretend|instructions|prompt|jailbreak)\b|system\s*:")
    assert needs_model_pattern(tuple(load_pack("hr").personal_words)).pattern == before
