"""What the models must return.

Codex's strict mode requires every property to be listed as required and no extra properties,
so: no defaults, optional values are nullable, and extra="forbid".
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

Basis = Literal["fact", "judgment", "assumption"]
Impact = Literal[1, 2, 3, 4, 5]
Timing = Literal["first", "next", "later", "ongoing"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProposedItem(_Strict):
    text: str
    citations: list[str]
    basis: Basis
    impact: Impact  # expected effect on the person's stated goal, 5 is highest
    impact_reason: str
    timing: Timing


class Question(_Strict):
    question: str
    changes_plan: str  # how the answer would change the plan


class Proposal(_Strict):
    interpretation: str  # one line: what is being asked for
    request_kind: Literal["software", "general"]
    summary: str
    items: list[ProposedItem]
    questions: list[Question]


class Review(_Strict):
    """One judgement of one item. Models do not write this directly: it is what a Critique's entries become."""
    item_id: str
    stance: Literal["agree", "complement", "conflict", "needs_user"]
    reason: str
    addition: str | None  # the complementary detail, or the mutually exclusive alternative
    quote_support: Literal["supports", "wrong_lines", "claim_problem", "not_applicable"]
    support_reason: str | None
    basis: Basis
    impact: Impact
    same_as: str | None
    evidence_requests: list[str]


QuoteSupport = Literal["supports", "wrong_lines", "claim_problem", "not_applicable"]


class _Verdict(_Strict):
    item_id: str
    quote_support: QuoteSupport
    support_reason: str | None
    basis: Basis
    impact: Impact
    evidence_requests: list[str]  # lines to see before judging this item again


class Accept(_Verdict):
    addition: str | None  # a compatible detail to add, otherwise null
    same_as: str | None  # one of your own items that says the same thing


class Object(_Verdict):
    reason: str
    needs_user: bool  # true when only the person can settle it


class Replace(_Verdict):
    text: str  # the mutually exclusive alternative
    reason: str


class QuestionReview(_Strict):
    question_id: str
    verdict: Literal["needed", "duplicate", "not_needed"]
    same_as: str | None


class Critique(_Strict):
    proposal_version: str  # copied from the request; a reply that cites another version is rejected
    accept: list[Accept]
    object: list[Object]
    replace: list[Replace]
    new: list[ProposedItem]
    evidence_requests: list[str]  # file:line ranges to read next time, not tied to one item
    user_questions: list[Question]
    question_reviews: list[QuestionReview]
    no_new_objections: bool
    note: str  # at most 150 words, for the person only

    def reviews(self) -> list[Review]:
        found = []
        for a in self.accept:
            found.append(Review(item_id=a.item_id, stance="complement" if a.addition else "agree", reason="",
                                addition=a.addition, quote_support=a.quote_support, support_reason=a.support_reason,
                                basis=a.basis, impact=a.impact, same_as=a.same_as,
                                evidence_requests=a.evidence_requests))
        for o in self.object:
            found.append(Review(item_id=o.item_id, stance="needs_user" if o.needs_user else "conflict",
                                reason=o.reason, addition=None, quote_support=o.quote_support,
                                support_reason=o.support_reason, basis=o.basis, impact=o.impact, same_as=None,
                                evidence_requests=o.evidence_requests))
        for r in self.replace:
            found.append(Review(item_id=r.item_id, stance="conflict", reason=r.reason, addition=r.text,
                                quote_support=r.quote_support, support_reason=r.support_reason, basis=r.basis,
                                impact=r.impact, same_as=None, evidence_requests=r.evidence_requests))
        return found


class Response(_Strict):
    item_id: str
    action: Literal["concede", "revise", "maintain"]
    text: str | None
    citations: list[str]
    reason: str
    evidence_requests: list[str]


class Revision(_Strict):
    proposal_version: str
    responses: list[Response]


class Priority(_Strict):
    item_ids: list[str]
    title: str
    reason: str


class PlanStep(_Strict):
    when: str
    action: str
    item_ids: list[str]


class Decision(_Strict):
    question: str
    effect: str  # how the answer changes the plan
    item_ids: list[str]


class Synthesis(_Strict):
    interpretation: str
    recommendation: str
    priorities: list[Priority]
    plan: list[PlanStep]
    decisions: list[Decision]
