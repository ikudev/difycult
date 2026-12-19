"""Custom pydantic-evals evaluator for Dify Agent Skills progressive-disclosure activation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext


@dataclass
class SkillActivated(Evaluator[Any, Any, Any]):
    """Verify which Dify Agent Skills were activated and which bundled files were read.

    * ``expected``: skills that MUST have been activated via ``activate_skill``;
    * ``forbidden``: skills that MUST NOT have been activated (negative trigger / disambiguation);
    * ``exact``: when True, no skills other than ``expected`` may be activated;
    * ``files_read``: bundled paths (``references/guide.md`` or ``skill:references/guide.md``) that must be read.
    """

    expected: Optional[List[str]] = None
    forbidden: Optional[List[str]] = None
    exact: bool = False
    files_read: Optional[List[str]] = None
    evaluation_name: Optional[str] = field(default=None)

    def evaluate(self, ctx: EvaluatorContext[Any, Any, Any]) -> EvaluationReason:
        attrs = ctx.attributes or {}
        actual = attrs.get("activated_skills")
        if not isinstance(actual, list):
            return EvaluationReason(value=False, reason="No skill activations recorded")

        actual_set = set(str(x) for x in actual)
        expected_list = list(self.expected or [])
        forbidden_list = list(self.forbidden or [])
        problems: list[str] = []

        missing = [s for s in expected_list if s not in actual_set]
        if missing:
            problems.append(f"expected skill(s) not activated: {missing}")

        hit_forbidden = [s for s in forbidden_list if s in actual_set]
        if hit_forbidden:
            problems.append(f"forbidden skill(s) activated: {hit_forbidden}")

        if self.exact:
            unexpected = sorted(actual_set - set(expected_list))
            if unexpected:
                problems.append(f"unexpected extra skill(s) activated: {unexpected}")

        if self.files_read:
            actual_files = set(str(x) for x in (attrs.get("skill_files_read") or []))
            unread = [p for p in self.files_read if p not in actual_files]
            if unread:
                problems.append(f"expected skill file(s) not read: {unread}")

        if problems:
            return EvaluationReason(value=False, reason="; ".join(problems) + f" (activated: {actual})")
        return EvaluationReason(value=True, reason=f"Skills OK: {actual}")


__all__ = ["SkillActivated"]
