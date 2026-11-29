"""Demo personas used by the CLI, the notebook and the evaluation scenarios."""
from __future__ import annotations

from datetime import date

from rental_agent.config import DEMO_OFFICE
from rental_agent.contracts import AmenityNeed, DateWindow, LatLng, Place, UserRequirement


def p1_raffles_place() -> UserRequirement:
    """Main demo persona: works at Raffles Place, wants a whole 1-bedroom unit from early January."""
    return UserRequirement(
        anchor=Place(name=DEMO_OFFICE["name"], latlng=LatLng(lat=DEMO_OFFICE["lat"], lng=DEMO_OFFICE["lng"]),
                     source="user"),
        budget_target=2500, budget_max=2800, unit_kind="whole_unit", bedrooms_min=1,
        move_in=DateWindow(earliest=date(2027, 1, 1), latest=date(2027, 1, 10)),
        max_commute_min=40, exclude_dual_key=True, hard=["exclude_dual_key"],
        provenance={"anchor": "user", "budget_max": "user", "unit_kind": "user", "move_in": "user"},
    )


def p4_jurong_tight_budget() -> UserRequirement:
    """Deliberately tight: should trigger relaxation options."""
    return UserRequirement(
        anchor=Place(name="Jurong East", latlng=LatLng(lat=1.3330, lng=103.7424), source="user"),
        budget_max=2000, unit_kind="whole_unit", bedrooms_min=1,
        move_in=DateWindow(earliest=date(2026, 12, 1), latest=date(2026, 12, 15)), max_commute_min=30,
        needs=[AmenityNeed(need_id="n1", raw_text="附近要有超市", amenity_type="supermarket", supported=False)],
    )
