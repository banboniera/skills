"""Pets and their microchips.

A microchip number identifies one animal across clinics, but each clinic keeps
its own pet record: `correct_microchip` changes only the calling clinic's record.
"""


def correct_microchip(records: dict, clinic_id: int, pet_id: int, chip: str) -> None:
    records[(clinic_id, pet_id)]["chip"] = chip
