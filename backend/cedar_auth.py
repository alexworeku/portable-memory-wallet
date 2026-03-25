from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.schema import MemoryBucketName


CedarAction = Literal["ListBucket", "GetObject", "PutObject", "DeleteObject"]

RESOURCE_DOMAINS: tuple[str, ...] = (
    "academic", "career", "profile", "goals", "canvas",
)


@dataclass(frozen=True, slots=True)
class CedarPolicyRule:
    policy_id: str
    effect: Literal["permit", "forbid"]
    principal: str
    action: CedarAction | Literal["*"]
    bucket: str  # domain name or "*"

    def matches(self, *, principal: str, action: CedarAction, bucket: str) -> bool:
        return (
            (self.principal == "*" or self.principal == principal)
            and (self.action == "*" or self.action == action)
            and (self.bucket == "*" or self.bucket == bucket)
        )


class CedarAuthorizer:
    def __init__(self, policies: list[CedarPolicyRule] | None = None) -> None:
        self.policies = policies or default_cedar_policies()

    def is_allowed(self, *, principal: str, action: CedarAction, bucket: str) -> bool:
        matching = [r for r in self.policies if r.matches(principal=principal, action=action, bucket=bucket)]
        if any(r.effect == "forbid" for r in matching):
            return False
        return any(r.effect == "permit" for r in matching)

    def authorize(self, *, principal: str, action: CedarAction, bucket: str) -> None:
        if not self.is_allowed(principal=principal, action=action, bucket=bucket):
            raise PermissionError(
                f"Cedar deny: principal={principal!r}, action={action!r}, bucket={bucket!r}."
            )


def default_cedar_policies() -> list[CedarPolicyRule]:
    policies: list[CedarPolicyRule] = []

    # Learner has full access to everything
    for action in ("GetObject", "ListBucket", "PutObject", "DeleteObject"):
        policies.append(CedarPolicyRule(f"p_learner_{action}_all", "permit", "learner", action, "*"))

    # Canvas sync can read/write academic and canvas domains
    for action in ("GetObject", "ListBucket", "PutObject"):
        for domain in ("academic", "canvas"):
            policies.append(CedarPolicyRule(f"p_canvas_{action}_{domain}", "permit", "canvas_sync", action, domain))

    # AI tutor can read all domains
    for action in ("GetObject", "ListBucket"):
        for domain in RESOURCE_DOMAINS:
            policies.append(CedarPolicyRule(f"p_tutor_{action}_{domain}", "permit", "tutor", action, domain))

    # Advisor can read academic and goals
    for action in ("GetObject", "ListBucket"):
        for domain in ("academic", "goals"):
            policies.append(CedarPolicyRule(f"p_advisor_{action}_{domain}", "permit", "advisor", action, domain))

    policies.append(CedarPolicyRule("p_admin_all", "permit", "admin", "*", "*"))
    return policies
