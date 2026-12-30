"""Plan gating, in one place: nothing else in the engine looks at a tier. Which plan has which insight, and which has the
email, is in finance_tracker/plans.py (INSIGHTS_FROM and `weekly_email`).

The in-app panel, the bell and push are open to every plan; the email digest is for the plans that include it. (Existing alerts keep their own plan rules in send_notifications.)
"""
from __future__ import annotations

from finance_tracker.plans import get_limit

from .types import Plan, Surface

EMAIL_SURFACES = frozenset({Surface.DIGEST, Surface.MONTHLY})


def plan_of(profile) -> Plan:
    return Plan.of(getattr(profile, 'active_tier', 'FREE'))


def rule_allowed(min_plan: Plan, plan: Plan) -> bool:
    return plan >= min_plan


def surface_allowed(surface: Surface, plan: Plan) -> bool:
    return bool(get_limit(plan.name, 'weekly_email')) if surface in EMAIL_SURFACES else True
