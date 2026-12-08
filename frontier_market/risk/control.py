"""
Decision Channels
=================

The control surface for running with or without a person deciding. A
:class:`DecisionChannel` answers, for one proposed discretionary mitigation,
whether to approve / deny / modify it.

Determinism is a property of the channel, not of "supervised mode":

- :class:`AutonomousChannel` — approves everything per policy (no input).
  Deterministic; default for headless training/backtests.
- :class:`CallbackChannel` — a script-supplied pure callable. Deterministic by
  default (the script vouches it is a pure function of the proposal/context), so
  it is replay-safe with no recording needed.
- :class:`TerminalChannel` — a human at a terminal. Live -> non-deterministic;
  its decisions are recorded by the engine so the run replays from the log.
- :class:`AgentChannel` — an external agent callable. Live -> non-deterministic
  by default; recorded like the terminal.
- :class:`RecordedChannel` — replays a recorded decision sequence.
  Deterministic; the record-and-replay vehicle that makes a supervised run
  reproducible.

A channel returning :data:`Outcome.MODIFY` supplies a replacement
:class:`~frontier_market.risk.actions.Mitigation` to enact instead of the
proposal (e.g. a human downgrading a freeze).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, List, Mapping, Optional, Protocol, Union

from .actions import Mitigation


class Outcome(Enum):
    APPROVE = "approve"
    DENY = "deny"
    MODIFY = "modify"


@dataclass(frozen=True)
class ChannelResponse:
    """A channel's answer for one proposed mitigation."""

    outcome: Outcome
    mitigation: Optional[Mitigation] = None  # the (possibly modified) action to enact

    @property
    def label(self) -> str:
        return self.outcome.value


class DecisionChannel(Protocol):
    """Decides the fate of a proposed discretionary mitigation."""

    name: str
    deterministic: bool

    def decide(self, proposal: Mitigation, context: Mapping[str, Any]) -> ChannelResponse:
        ...


# ----------------------------------------------------------------- coercion

_RawResponse = Union[ChannelResponse, Outcome, str, bool, None]


def _coerce(result: _RawResponse, proposal: Mitigation) -> ChannelResponse:
    """Normalize a channel callable's loose return into a ChannelResponse."""
    if isinstance(result, ChannelResponse):
        return result
    if isinstance(result, Outcome):
        return ChannelResponse(result, proposal)
    if isinstance(result, bool) or result is None:
        # True/None -> approve, False -> deny (ergonomic for simple callbacks).
        return ChannelResponse(Outcome.APPROVE if (result or result is None) else Outcome.DENY,
                               proposal)
    if isinstance(result, str):
        try:
            return ChannelResponse(Outcome(result.lower().strip()), proposal)
        except ValueError:
            return ChannelResponse(Outcome.APPROVE, proposal)
    raise TypeError(f"channel returned unsupported response type: {type(result)!r}")


# ------------------------------------------------------------------ channels

class AutonomousChannel:
    """Approve every proposal unchanged (hands-off, deterministic)."""

    name = "autonomous"
    deterministic = True

    def decide(self, proposal: Mitigation, context: Mapping[str, Any]) -> ChannelResponse:
        return ChannelResponse(Outcome.APPROVE, proposal)


class CallbackChannel:
    """A script-supplied decision callable.

    ``fn(proposal, context)`` may return a ChannelResponse, an Outcome, a string
    ("approve"/"deny"/"modify"), or a bool. Deterministic by default — set
    ``deterministic=False`` if the callback consults non-reproducible state.
    """

    def __init__(
        self,
        fn: Callable[[Mitigation, Mapping[str, Any]], _RawResponse],
        *,
        deterministic: bool = True,
        name: str = "callback",
    ) -> None:
        self._fn = fn
        self.deterministic = deterministic
        self.name = name

    def decide(self, proposal: Mitigation, context: Mapping[str, Any]) -> ChannelResponse:
        return _coerce(self._fn(proposal, context), proposal)


class AgentChannel(CallbackChannel):
    """An external agent's decision callable (live -> non-deterministic by default).

    Same contract as :class:`CallbackChannel`; the separate type documents intent
    (a remote/learned agent) and flips the determinism default so the engine
    records its decisions for replay.
    """

    def __init__(
        self,
        responder: Callable[[Mitigation, Mapping[str, Any]], _RawResponse],
        *,
        deterministic: bool = False,
        name: str = "agent",
    ) -> None:
        super().__init__(responder, deterministic=deterministic, name=name)


class TerminalChannel:
    """Interactive human-at-a-terminal channel (live -> non-deterministic).

    ``input_fn`` / ``output_fn`` are injectable for testing. A human types
    'a'(pprove) / 'd'(eny); empty or unknown input defaults to approve.
    """

    name = "terminal"
    deterministic = False

    def __init__(self, input_fn: Callable[[str], str] = input,
                 output_fn: Callable[[str], None] = print) -> None:
        self._input = input_fn
        self._output = output_fn

    def decide(self, proposal: Mitigation, context: Mapping[str, Any]) -> ChannelResponse:
        self._output(
            f"[RISK] proposed {proposal.kind.value} "
            f"on {proposal.participant_id or proposal.scope}: {proposal.reason}"
        )
        ans = (self._input("approve/deny? [A/d] ") or "a").strip().lower()
        outcome = Outcome.DENY if ans.startswith("d") else Outcome.APPROVE
        return ChannelResponse(outcome, proposal)


class RecordedChannel:
    """Replay a recorded sequence of decisions, in order (deterministic).

    Beyond the recorded length it approves (autonomous default) so a longer
    replay degrades safely rather than crashing.
    """

    name = "recorded"
    deterministic = True

    def __init__(self, decisions: List[ChannelResponse]) -> None:
        self._decisions = list(decisions)
        self._i = 0

    def decide(self, proposal: Mitigation, context: Mapping[str, Any]) -> ChannelResponse:
        if self._i < len(self._decisions):
            resp = self._decisions[self._i]
            self._i += 1
            return resp
        return ChannelResponse(Outcome.APPROVE, proposal)
