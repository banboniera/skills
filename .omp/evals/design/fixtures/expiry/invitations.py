from datetime import timedelta

OFFER_TTL = {'sms': timedelta(minutes=15), 'staff-link': timedelta(days=7)}


def issue(now, channel, uuid7):
    return {'id': uuid7(now), 'expires_at': now + OFFER_TTL[channel]}


def allowed_to_accept(offer, now):
    return now < offer['expires_at']
