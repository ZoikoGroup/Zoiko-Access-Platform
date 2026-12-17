"""A verified risk control for incident hand-off tests (G-08, DEV-645): a hand-off rests on one."""
import uuid

from foundation.cell_context import tenant_transaction
from modules.safety.models import ControlState, Hazard, HazardControl


def verified_control(world, state=ControlState.VERIFIED):
    """Make (once per world) a hazard with one control in `state` in this platform's register."""
    made = getattr(world, "_handoff_controls", {})
    if state in made:
        return made[state]
    scope = {"cell_id": world.ctx.cell_id, "tenant_id": world.ctx.tenant_id}
    with tenant_transaction(world.ctx):
        hazard = Hazard.objects.create(ref_no=f"H{uuid.uuid4().hex[:6]}", library="product",
                                       title="Results reach the wrong clinic", **scope)
        control = HazardControl.objects.create(
            hazard_ref=hazard.public_id, control_no=f"C-{uuid.uuid4().hex[:5]}",
            kind="fallback", description="Clinic phones every affected patient",
            implementation="procedure", test_ref="tests/test_incidents.py::test_x",
            proposed_by_ref="system", state=state, **scope)
    made[state] = control.public_id
    world._handoff_controls = made
    return control.public_id
