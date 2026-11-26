from dataclasses import dataclass


@dataclass(frozen=True)
class Invite:
    id: str
    workshop_id: str
    invited_by: str
    invited_phone: str
    pending: bool


def pending_for_staff(invites, workshop, staff_id, is_manager):
    return [i for i in invites if i.workshop_id == workshop and i.pending and (is_manager or i.invited_by == staff_id)]


def may_cancel(invite, workshop, staff_id, is_manager):
    return invite.pending and invite.workshop_id == workshop and (is_manager or invite.invited_by == staff_id)


def may_accept(invite, verified_phone):
    return invite.pending and verified_phone is not None and verified_phone == invite.invited_phone
