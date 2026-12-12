"""Run in OMP Python eval with Council(agent, wait). No model overrides."""

from secrets import SystemRandom
from time import monotonic
from types import MappingProxyType

_QUORUM = 2
_MEMBERS = (
    "council-opus",
    "council-fable",
    "council-neon",
    "council-sol",
    "council-astra",
)
_FRESH = """Work from the goal alone. Do not look up the incumbent solution, its
history or prior deliberations. If you encounter it, disclose that exposure."""
_RESEARCH = """Independently recommend a solution. Challenge the premise if warranted.
Research the web, primary documentation and working implementations where relevant;
choose sources yourself. Identify the strongest objection, what would change your
answer, and any material gap in the evidence."""
_CHECK = """Investigate this question independently. Report the observed result,
what it rules out, and any limits. Distinguish an invalid check from a negative result."""


def _collect(handle):
    # Python's group wait raises at the first pending handle, even with
    # raise_errors=False. Recover later answers from the same jobs, not reruns.
    try:
        return handle.wait(timeout=0)
    except RuntimeError as error:
        return error
    except TimeoutError:
        return _stop(handle)


def _stop(handle):
    try:
        handle.cancel()
        return handle.wait(timeout=1)  # May have finished just before cancellation.
    except (TimeoutError, RuntimeError) as error:
        detail = str(error)
    try:
        if handle.status in {"cancelled", "failed"}:
            return RuntimeError(f"deadline: {detail}")
    except RuntimeError as error:
        detail = f"{detail}; status: {error}"
    return RuntimeError(f"{handle.id}: stop unconfirmed: {detail}")


class Council:
    def __init__(self, spawn, wait):
        self._spawn = spawn
        self._wait = wait
        self._authors = {}

    def _run(self, jobs, seconds):
        deadline = monotonic() + seconds
        handles, answers, missing = {}, {}, {}
        for key, (member, prompt) in jobs.items():
            try:
                handles[key] = self._spawn(prompt, agent=member)
            except RuntimeError as error:
                missing[key] = str(error)
        if handles:
            try:
                results = self._wait(
                    list(handles.values()),
                    timeout=max(0, deadline - monotonic()),
                    raise_errors=False,
                )
            except TimeoutError:
                results = [_collect(handle) for handle in handles.values()]
            except RuntimeError as error:
                missing["barrier"] = str(error)
                results = [_collect(handle) for handle in handles.values()]
            for key, result in zip(handles, results, strict=True):
                if isinstance(result, str) and result.strip():
                    answers[key] = result
                else:
                    missing[key] = str(result).strip() or "empty reply"
        return answers, missing

    def discover(self, brief, *, fresh):
        prompt = "\n\n".join(filter(None, [_FRESH if fresh else "", _RESEARCH, brief]))
        answers, missing = self._run({m: (m, prompt) for m in _MEMBERS}, 240)
        order = list(answers)
        SystemRandom().shuffle(order)
        self._authors = dict(zip("ABCDE", order, strict=False))
        frozen = {label: answers[name] for label, name in self._authors.items()}
        return MappingProxyType(frozen), missing

    def verify(self, questions):
        """Map check IDs to (author labels to exclude, self-contained question)."""
        if len(self._authors) < _QUORUM:
            msg = "Need at least two independent answers"
            raise ValueError(msg)
        assigned, missing = {}, {}

        def assign(key, seen):
            # Move an earlier check only if it can keep an independent reviewer.
            for reviewer in self._authors:
                if reviewer in seen or reviewer in questions[key][0]:
                    continue
                seen.add(reviewer)
                if reviewer not in assigned or assign(assigned[reviewer], seen):
                    assigned[reviewer] = key
                    return True
            return False

        for key, (authors, _) in questions.items():
            if set(authors) - self._authors.keys():
                msg = f"Unknown author in {key}"
                raise ValueError(msg)
            if not assign(key, set()):
                missing[key] = "No independent verifier available; chair must check"
        jobs = {
            key: (self._authors[reviewer], f"{_CHECK}\n\n{questions[key][1]}")
            for reviewer, key in assigned.items()
        }
        findings, failures = self._run(jobs, 120)
        return findings, missing | failures
