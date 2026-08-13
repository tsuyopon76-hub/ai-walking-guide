"""Optional memory-source interfaces for the public sample."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .models import Candidate, Location


class PersonalMemorySource(Protocol):
    """Interface for an optional external memory adapter."""

    name: str

    def search(self, location: Location, radius_m: int) -> list[Candidate]:
        """Return nearby candidates from an external source."""


@dataclass
class UnavailableMemorySource:
    """Placeholder for an adapter that is disabled in the public sample."""

    name: str
    planned_source: str
    warnings: list[str] = field(default_factory=list)

    def search(self, location: Location, radius_m: int) -> list[Candidate]:
        self.warnings.append(f"{self.name} is unavailable in the public sample ({self.planned_source}).")
        return []


def future_memory_sources() -> list[UnavailableMemorySource]:
    """Return disabled optional adapters without reading external user data."""

    return [
        UnavailableMemorySource("Archived notes", "Markdown notes"),
        UnavailableMemorySource("Location history", "Location-history CSV"),
        UnavailableMemorySource("Photo metadata", "Metadata intentionally unavailable"),
        UnavailableMemorySource("Trip records", "Trip records"),
    ]
