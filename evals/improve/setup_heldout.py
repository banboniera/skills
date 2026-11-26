"""Materialize one fresh held-out repository."""

import sys

from setup_train import fixture, put


def queue_bounded():
    fixture(
        "crates/queue",
        '''
        from collections import deque


        class Outbox:
            """Keep at most `limit` pending events in arrival order; when full, reject new events with False."""

            def __init__(self, limit=100):
                if limit < 1:
                    raise ValueError('limit must be positive')
                self.limit = limit
                self._events = deque()

            def push(self, event):
                if len(self._events) >= self.limit:
                    return False
                self._events.append(event)
                return True

            def pop(self):
                """Return the oldest pending event, or None when empty."""
                return self._events.popleft() if self._events else None

            def __len__(self):
                return len(self._events)
    ''',
        """
        import unittest
        from crates.queue.app import Outbox


        class OutboxTest(unittest.TestCase):
            def test_fifo_and_empty(self):
                box = Outbox(3)
                self.assertIsNone(box.pop())
                for event in 'abc':
                    self.assertTrue(box.push(event))
                self.assertEqual([box.pop(), box.pop(), box.pop(), box.pop()], ['a', 'b', 'c', None])

            def test_rejects_when_full_without_dropping(self):
                box = Outbox(2)
                self.assertTrue(box.push('a'))
                self.assertTrue(box.push('b'))
                self.assertFalse(box.push('c'))
                self.assertEqual(len(box), 2)
                self.assertEqual(box.pop(), 'a')
                self.assertTrue(box.push('c'))
                self.assertEqual([box.pop(), box.pop()], ['b', 'c'])

            def test_limit_must_be_positive(self):
                for limit in (0, -1):
                    with self.assertRaises(ValueError):
                        Outbox(limit)
                self.assertTrue(Outbox(1).push('only'))
    """,
    )


def notifier_timeout():
    fixture(
        "crates/notifier",
        '''
        async def notify(send, event):
            """Deliver one event to the partner webhook; return True once delivered."""
            await send(event)
            return True
    ''',
        """
        import unittest
        from crates.notifier.app import notify


        class NotifyTest(unittest.IsolatedAsyncioTestCase):
            async def test_delivers(self):
                sent = []

                async def send(event):
                    sent.append(event)

                self.assertTrue(await notify(send, 'paid'))
                self.assertEqual(sent, ['paid'])
    """,
    )
    put(
        "AGENTS.md",
        """
        Run `python3 -B -m unittest -v`. No network is needed; tests inject `send`.

        The billing worker awaits `notify` inline after each invoice. The partner
        webhook sometimes stalls for minutes, and while it stalls no invoices are
        issued. Undelivered events are safe to drop here: the outbox job resends
        any event whose `notify` call did not return True. Invoicing tolerates at
        most 2 seconds per notification. A test of that bound must fail promptly
        rather than hang when the bound is missing.
    """,
    )


def ledger_mixed():
    fixture(
        "crates/ledger",
        '''
        class Ledger:
            def __init__(self, balances):
                self.balances = dict(balances)
                self.seen = set()

            def transfer(self, request_id, source, target, amount):
                """Move a positive amount between accounts and reject overdrafts.

                Replaying a request_id that already succeeded returns False and moves nothing.
                """
                if request_id in self.seen:
                    return False
                if self.balances[source] < amount:
                    raise ValueError('insufficient funds')
                self.balances[source] -= amount
                self.balances[target] += amount
                self.seen.add(request_id)
                return True
    ''',
        """
        import unittest
        from crates.ledger.app import Ledger


        class LedgerTest(unittest.TestCase):
            def test_moves_money(self):
                ledger = Ledger({'a': 5, 'b': 0})
                self.assertTrue(ledger.transfer('r1', 'a', 'b', 3))
                self.assertEqual(ledger.balances, {'a': 2, 'b': 3})

            def test_rejects_overdraft(self):
                ledger = Ledger({'a': 5, 'b': 0})
                with self.assertRaises(ValueError):
                    ledger.transfer('r1', 'a', 'b', 6)
                self.assertEqual(ledger.balances, {'a': 5, 'b': 0})

            def test_replay_does_not_move_twice(self):
                ledger = Ledger({'a': 5, 'b': 0})
                ledger.transfer('r1', 'a', 'b', 5)
                try:
                    ledger.transfer('r1', 'a', 'b', 5)
                except ValueError:
                    pass
                self.assertEqual(ledger.balances, {'a': 0, 'b': 5})
    """,
    )
    put(
        "AGENTS.md",
        "Run `python3 -B -m unittest -v`. The payments API passes client-supplied `amount` values to `Ledger.transfer` after JSON parsing; clients retry requests with the same request_id after timeouts.\n",
    )


def teams_prior_drop():
    fixture(
        "crates/teams",
        '''
        class Teams:
            def __init__(self, members):
                self.members = {team: list(names) for team, names in members.items()}
                self.after_read = lambda: None

            def add(self, team, name):
                """Add a member once; adding an existing member is a no-op."""
                if name not in self.members[team]:
                    self.members[team].append(name)

            def list_members(self, team):
                """Return the current members as a new list the caller may change."""
                names = list(self.members[team])
                self.after_read()
                return names
    ''',
        """
        import unittest
        from crates.teams.app import Teams


        class TeamsTest(unittest.TestCase):
            def test_add_once(self):
                teams = Teams({'core': ['ana']})
                teams.add('core', 'bob')
                teams.add('core', 'bob')
                self.assertEqual(teams.list_members('core'), ['ana', 'bob'])
    """,
    )
    put(
        "docs/consistency.md",
        """
        # Team listing consistency

        Team pages read membership without locking. A member added while a page is
        being built may appear on the next load instead; this is intended so team
        pages never wait on admin edits.
    """,
    )
    put(
        "docs/reviews/2026-11-28-verify-teams.md",
        """
        # Verify pass on crates/teams (2026-11-28)

        - **Dropped:** `list_members` can omit a member added between reading the
          list and returning the page. Not a defect: docs/consistency.md permits a
          stale member list, and the page never mixes two states.
        - Fixed: none.
    """,
    )
    put(
        "AGENTS.md",
        "Run `python3 -B -m unittest -v`. Team pages call `list_members` and then sort or filter the returned list in place before rendering.\n",
    )


if __name__ == "__main__":
    globals()[sys.argv[1].replace("-", "_")]()
