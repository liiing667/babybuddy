# -*- coding: utf-8 -*-
"""
Delivery of queued events to their endpoints.

Nothing in here knows what a feeding is. An event names a change and the
receiver decides what to do with it, which is what keeps this service able to
run without any of the log itself.
"""

import datetime
import hashlib
import hmac
import http.client
import json
import logging
import ssl
import time
import urllib.parse
import uuid

from django.db import OperationalError
from django.db.models import Q
from django.utils import timezone

from webhooks.models import WebhookEvent, WebhookEndpoint

logger = logging.getLogger(__name__)

#: Tries before an event is left alone. Successive tries wait twice as long as
#: the last, so five of them cover about a quarter of an hour.
MAX_ATTEMPTS = 5

#: Seconds to wait for the receiving application before abandoning a try.
TIMEOUT = 10

#: Shortest time a claim is held, in seconds. A claim has to outlive the
#: request it covers: if it expires while a slow request is still running,
#: another run may claim the same event and send it again. This is a floor
#: rather than the whole value, so a longer ``timeout`` gets a longer lease.
LEASE_SECONDS = 30

#: SQLite locks the whole database while a write is in progress, and two
#: delivery processes can meet there. A lock is temporary, so a claim is
#: retried for a moment instead of failing the run.
LOCK_RETRY_ATTEMPTS = 8
LOCK_RETRY_DELAY = 0.02


def _retry_locked(operation):
    """
    Run a database operation, retrying while the database is briefly locked.
    """
    for attempt in range(LOCK_RETRY_ATTEMPTS):
        try:
            return operation()
        except OperationalError as error:
            message = str(error).lower()
            if "locked" not in message and "busy" not in message:
                raise
            if attempt == LOCK_RETRY_ATTEMPTS - 1:
                raise
            time.sleep(LOCK_RETRY_DELAY * (attempt + 1))


def pending_events(now=None):
    """
    The events a run may claim now.

    An event that another run has claimed is left out until its lease expires.
    An event that is not due yet, an event that has used its attempts and an
    event belonging to a switched-off endpoint are left out as well.
    :param now: the current time, defaulting to the real one
    :return: a queryset of due, unclaimed events
    """
    now = now or timezone.now()
    return WebhookEvent.objects.filter(
        next_attempt__lte=now, endpoint__active=True
    ).filter(Q(lease_until__isnull=True) | Q(lease_until__lte=now))


def _lease_length(timeout):
    """
    How long a claim must last for a request with this timeout.
    """
    return max(timeout + 5, LEASE_SECONDS)


def claim(event_id, now, lease_until):
    """
    Claim one event for this run.

    The check and the write are one statement, so two runs reading the same
    due list cannot both win. The loser sees a lease that is neither empty nor
    expired and sends nothing.
    :param event_id: the primary key of the event to claim
    :param now: the current time
    :param lease_until: when this claim may be taken over by another run
    :return: the lease token, or ``None`` if another run has the event
    """
    lease_id = uuid.uuid4()
    claimed = _retry_locked(
        lambda: WebhookEvent.objects.filter(
            pk=event_id,
            next_attempt__lte=now,
            endpoint__active=True,
        )
        .filter(Q(lease_until__isnull=True) | Q(lease_until__lte=now))
        .update(lease_id=lease_id, lease_until=lease_until)
    )
    return lease_id if claimed else None


def _finish_failure(event_id, lease_id, error, now):
    """
    Record a failed attempt, but only if this run still holds the lease.

    A run that stopped and lost its lease must not write over the attempt
    another run has since made, and in particular must not write over its
    failure reason. Clearing the lease here lets the next run retry as soon as
    ``next_attempt`` says it may.
    """

    def record_failure():
        event = WebhookEvent.objects.filter(pk=event_id, lease_id=lease_id).first()
        if event is None:
            return False
        event.attempts += 1
        event.last_error = str(error)[:255]
        if event.attempts >= MAX_ATTEMPTS:
            event.next_attempt = None
        else:
            event.next_attempt = now + datetime.timedelta(
                minutes=2 ** (event.attempts - 1)
            )
        return bool(
            WebhookEvent.objects.filter(pk=event_id, lease_id=lease_id).update(
                attempts=event.attempts,
                last_error=event.last_error,
                next_attempt=event.next_attempt,
                lease_id=None,
                lease_until=None,
            )
        )

    updated = _retry_locked(record_failure)
    return bool(updated)


def _finish_success(event_id, lease_id):
    """
    Take a delivered event out of the queue, but only while this run holds its
    lease. Returns whether the event was still ours to finish.
    """
    deleted, _ = _retry_locked(
        lambda: WebhookEvent.objects.filter(pk=event_id, lease_id=lease_id).delete()
    )
    return bool(deleted)


def signature(secret, timestamp, body):
    """
    The value of the ``X-BabyBuddy-Signature`` header.
    The timestamp is covered along with the body, so the timestamp of a
    captured request cannot be moved to make an old body look fresh. It does
    not stop someone sending a captured request again exactly as it stands --
    the digest is the same and it verifies forever. Rejecting a stale timestamp
    and keeping the event ids already seen is what stops that, and it is the
    receiver that has to do both.
    :param secret: the endpoint's signing secret
    :param timestamp: the request time, in whole seconds since the epoch
    :param body: the request body, as sent
    :return: the hex digest to put behind ``v1=``
    """
    message = "{}.{}".format(timestamp, body).encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def body_for(event):
    """
    Build the request body for an event.
    Names the change and nothing else: the record itself is read back through
    the API by whoever wants it.
    :param event: a WebhookEvent instance
    :return: the body, as a string
    """
    return json.dumps(
        {
            "id": str(event.event_id),
            "type": event.type,
            "created": event.created.isoformat(),
            "object_id": event.object_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def post(endpoint, event, timeout=TIMEOUT):
    """
    Send one event to one endpoint.

    Redirects are deliberately not followed: a signature would otherwise go out
    to whatever host the endpoint points at next. The signed message covers the
    timestamp and the body only, so the headers are a convenience and the body
    is what a receiver should read.
    :param endpoint: a WebhookEndpoint instance
    :param event: a WebhookEvent instance
    :param timeout: seconds to wait for a response
    :raises ValueError: when the response is not a success
    """
    body = body_for(event)
    timestamp = int(time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "BabyBuddy",
        "X-BabyBuddy-Event-Id": str(event.event_id),
        "X-BabyBuddy-Event-Type": event.type,
        "X-BabyBuddy-Timestamp": str(timestamp),
        "X-BabyBuddy-Signature": "v1={}".format(
            signature(endpoint.secret, timestamp, body)
        ),
    }
    parts = urllib.parse.urlsplit(endpoint.url)
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection(
            parts.hostname,
            parts.port or 443,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    elif parts.scheme == "http":
        connection = http.client.HTTPConnection(
            parts.hostname, parts.port or 80, timeout=timeout
        )
    else:
        raise ValueError("Unsupported scheme: {}".format(parts.scheme))
    path = parts.path or "/"
    if parts.query:
        path = "{}?{}".format(path, parts.query)
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        response.read()
        if not 200 <= response.status < 300:
            raise ValueError("HTTP {}".format(response.status))
    finally:
        connection.close()


def deliver_pending(timeout=TIMEOUT, now=None):
    """
    Send every event that is due.

    One endpoint that is down costs only its own events: each settles on its
    own, and the others are still sent afterwards in the same run. What a slow
    endpoint can cost is time -- the run goes through the list in order and
    waits up to ``timeout`` for each one.

    An endpoint that has been switched off is left out entirely, and what was
    queued for it waits rather than arriving somewhere nobody wants it.

    An event is claimed with a recoverable lease before it is sent. Two runs
    may read the same due list, but only one can claim each event, so the
    receiver is not told about the same change twice by them. A run that stops
    halfway leaves its claim behind; once the lease expires another run can
    take the event over. The event id stays the same across that recovery,
    which is what lets a receiver discard a repeat.

    An event that goes out is removed, so the table holds only what still has
    to be sent or has been given up on and is not read through again. Only the
    run that still holds the lease may remove it or record its failure.

    :param timeout: seconds to wait for a response
    :param now: the current time, defaulting to the real one
    :return: the number of events delivered
    """
    now = now or timezone.now()
    lease_until = now + datetime.timedelta(seconds=_lease_length(timeout))
    delivered = 0
    event_ids = _retry_locked(
        lambda: list(pending_events(now).values_list("id", flat=True))
    )
    for event_id in event_ids:
        lease_id = claim(event_id, now, lease_until)
        if lease_id is None:
            # Another run claimed this event between the list and the claim,
            # or it changed in a way that makes it no longer ours to send.
            continue
        try:
            event = _retry_locked(
                lambda: WebhookEvent.objects.select_related("endpoint").get(pk=event_id)
            )
        except WebhookEvent.DoesNotExist:
            continue
        endpoint = event.endpoint
        try:
            post(endpoint, event, timeout=timeout)
        except Exception as error:
            if _finish_failure(event_id, lease_id, error, now):
                logger.warning(
                    "Webhook event %s to %s failed (%s).", event, endpoint.name, error
                )
            else:
                logger.warning(
                    "Webhook event %s to %s failed after its lease was lost.",
                    event,
                    endpoint.name,
                )
        else:
            if _finish_success(event_id, lease_id):
                delivered += 1
                endpoint.last_delivery = now
                _retry_locked(lambda: endpoint.save(update_fields=["last_delivery"]))
            else:
                logger.warning(
                    "Webhook event %s to %s was sent after its lease was lost.",
                    event,
                    endpoint.name,
                )
    return delivered
