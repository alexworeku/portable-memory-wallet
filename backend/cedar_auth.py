from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.schema import MemoryBucketName


CedarAction = Literal["ListBucket", "GetObject", "PutObject", "DeleteObject"]

BUCKET_NAMES: tuple[MemoryBucketName, ...] = (
    "profile",
    "goals",
    "progress",
    "performance",
    "knowledge_gaps",
    "mastery",
    "preferences",
    "schedule",
)


@dataclass(frozen=True, slots=True)
class CedarPolicyRule:
    policy_id: str
    effect: Literal["permit", "forbid"]
    principal: str
    action: CedarAction | Literal["*"]
    bucket: MemoryBucketName | Literal["*"]

    def matches(self, *, principal: str, action: CedarAction, bucket: MemoryBucketName) -> bool:
        return (
            (self.principal == "*" or self.principal == principal)
            and (self.action == "*" or self.action == action)
            and (self.bucket == "*" or self.bucket == bucket)
        )


class CedarAuthorizer:
    def __init__(self, policies: list[CedarPolicyRule] | None = None) -> None:
        self.policies = policies or default_cedar_policies()

    def is_allowed(self, *, principal: str, action: CedarAction, bucket: MemoryBucketName) -> bool:
        matching = [r for r in self.policies if r.matches(principal=principal, action=action, bucket=bucket)]
        if any(r.effect == "forbid" for r in matching):
            return False
        return any(r.effect == "permit" for r in matching)

    def authorize(self, *, principal: str, action: CedarAction, bucket: MemoryBucketName) -> None:
        if not self.is_allowed(principal=principal, action=action, bucket=bucket):
            raise PermissionError(
                f"Cedar deny: principal={principal!r}, action={action!r}, bucket={bucket!r}."
            )


def default_cedar_policies() -> list[CedarPolicyRule]:
    policies: list[CedarPolicyRule] = []

    for action in ("GetObject", "ListBucket", "PutObject"):
        for bucket in BUCKET_NAMES:
            policies.append(CedarPolicyRule(f"p_canvas_sync_{action}_{bucket}", "permit", "canvas_sync", action, bucket))

    for action in ("GetObject", "ListBucket", "PutObject", "DeleteObject"):
        policies.append(CedarPolicyRule(f"p_learner_{action}_all", "permit", "learner", action, "*"))

    for action in ("GetObject", "ListBucket"):
        for bucket in BUCKET_NAMES:
            policies.append(CedarPolicyRule(f"p_tutor_{action}_{bucket}", "permit", "tutor", action, bucket))

    for action in ("GetObject", "ListBucket"):
        for bucket in ("goals", "progress", "performance", "resources"):
            policies.append(CedarPolicyRule(f"p_advisor_{action}_{bucket}", "permit", "advisor", action, bucket))

    policies.append(CedarPolicyRule("p_admin_all", "permit", "admin", "*", "*"))
    return policies
