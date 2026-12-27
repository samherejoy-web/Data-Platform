"""The form of a source of signals.

An adapter reads the interface of a provider whose licence permits this use. No adapter reads a
website. There is no adapter for a real provider yet, because the user selects the provider.
"""

from collections.abc import AsyncIterator, Sequence
from datetime import date
from typing import Protocol

from prooflead.signals.models import Signal


class SignalSource(Protocol):
    def fetch(self, since: date) -> AsyncIterator[Signal]:
        """The signals from this day, the oldest first. An error stops the source for this day."""
        ...


class StubSource:
    """A source for tests and for local work."""

    def __init__(self, signals: Sequence[Signal], fault_after: int | None = None) -> None:
        self.signals = signals
        self.fault_after = fault_after
        self.asked: list[date] = []

    async def fetch(self, since: date) -> AsyncIterator[Signal]:
        self.asked.append(since)
        for number, signal in enumerate(self.signals):
            if number == self.fault_after:
                raise ConnectionError("the provider does not answer")
            if signal.on >= since:
                yield signal
