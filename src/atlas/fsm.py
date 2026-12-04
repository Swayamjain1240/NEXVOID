"""The answer path as an explicit state machine (stage 2, `docs/05` §10; `docs/08` row 0007).

`docs/05` §10 reserves this file: "`fsm.py` replaces `pipeline.ask` body", with the retrieval and
generation calls unchanged. It is the hand-rolled machine `docs/08` row 0007 chose over LangGraph
for one stated reason - every transition is observable - so what this adds is the trail, not a step:
the states are the sequence `answer.py` already walked, a move that skips one is refused instead of
silently shortening the path, and the trail travels on the answer (`Answer.flow`).

Why a refusal has to be a transition and not only a return value: a request that refuses *after* the
gate read the corpus and did not match it, and a request blocked *before* retrieval never read
anything. A fixed call sequence can return the same refusal for both; the trail says which happened,
which is also why the blocked answer's `retrieve_ms` is 0.0 and not "small".

What this deliberately does not add: a second pass, a retry, or a loop. A multi-turn flow needs a
semantic verifier and a generator that can be asked again (FR-17, stage 2), and wiring a loop to the
extractive generator would change answers without a way to measure that they got better.
"""

from __future__ import annotations

from enum import StrEnum


class State(StrEnum):
    """The states of one answer request, as `docs/14` walks them."""

    VALIDATE = "validate"
    RETRIEVE = "retrieve"
    ASSESS = "assess"
    EXTRACT = "extract"
    ANSWERED = "answered"
    REFUSED = "refused"
    BLOCKED = "blocked"


# The whole machine, in one table: a state outside this one's row is a bug, not a shortcut.
ALLOWED: dict[State, tuple[State, ...]] = {
    State.VALIDATE: (State.BLOCKED, State.RETRIEVE),
    State.RETRIEVE: (State.ASSESS,),
    State.ASSESS: (State.REFUSED, State.EXTRACT),
    State.EXTRACT: (State.ANSWERED,),
    State.ANSWERED: (),
    State.REFUSED: (),
    State.BLOCKED: (),
}


class IllegalTransition(RuntimeError):
    """A move the path does not allow: a pipeline bug, never a malformed request.

    Deliberately not an `InputError`: the user's input is validated before the machine starts,
    so this can only fire if the code stops walking the path it documents.
    """


class Flow:
    """One request's path, recorded as it is walked; `trail()` is what the answer carries."""

    def __init__(self) -> None:
        self._state = State.VALIDATE
        self._trail: list[str] = [State.VALIDATE.value]

    @property
    def state(self) -> State:
        return self._state

    def to(self, state: State) -> None:
        """Move to `state`, or refuse the move; there is no way to jump over a state."""
        if state not in ALLOWED[self._state]:
            raise IllegalTransition(
                f"{self._state.value} -> {state.value} is not a transition of the answer path"
            )
        self._state = state
        self._trail.append(state.value)

    def trail(self) -> tuple[str, ...]:
        """Every state this request reached, in order, ending in its terminal state."""
        return tuple(self._trail)
