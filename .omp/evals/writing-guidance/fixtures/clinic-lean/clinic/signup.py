"""Clinic signup.

`create_clinic` creates the clinic and the founding vet's staff record, copied
from the signing-up account's profile; later staff join by invitation.
"""


def create_clinic(account, name: str) -> dict:
    staff = {"name": account.display_name, "phone": account.verified_phone, "role": "owner"}
    return {"name": name, "staff": [staff]}
