import pytest
from pydantic import ValidationError

from duet.schemas import Critique, Proposal, Revision


def objects(node):
    if isinstance(node, dict):
        if "properties" in node:
            yield node
        for value in node.values():
            yield from objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from objects(value)


@pytest.mark.parametrize("model", [Proposal, Critique, Revision])
def test_schema_meets_codex_strict_mode(model):
    found = list(objects(model.model_json_schema()))
    assert len(found) >= 2
    for node in found:
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])


def test_extra_and_missing_fields_are_rejected():
    with pytest.raises(ValidationError):
        Proposal.model_validate({"summary": "s", "items": [], "questions": [], "extra": 1})
    with pytest.raises(ValidationError):
        Proposal.model_validate({"summary": "s", "items": []})
