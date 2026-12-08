"""Appointment requests sent by pet owners."""

from dataclasses import dataclass


@dataclass
class Request:
    clinic_id: int
    pet_id: int
    phone: str
    note: str


def create_request(account, clinic_id: int, pet_id: int, note: str) -> Request:
    return Request(clinic_id, pet_id, account.verified_phone, note)
