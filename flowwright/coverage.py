"""Coverage policy: required Action patterns plus time-bounded project waivers."""

from __future__ import annotations

import dataclasses
import datetime as dt
import fnmatch
from collections.abc import Iterable, Mapping
from typing import Any


@dataclasses.dataclass(frozen=True)
class CoverageWaiver:
    action: str
    reason: str
    owner: str
    expires: dt.date

    def as_dict(self) -> dict[str, str]:
        return {
            "action": self.action,
            "reason": self.reason,
            "owner": self.owner,
            "expires": self.expires.isoformat(),
        }


@dataclasses.dataclass(frozen=True)
class CoveragePolicy:
    required: tuple[str, ...] = ()
    waivers: tuple[CoverageWaiver, ...] = ()

    @classmethod
    def from_config(cls, config: Any) -> "CoveragePolicy":
        if config is None:
            return cls()
        if not isinstance(config, Mapping):
            raise ValueError("coverage must be an object")
        unknown = set(config) - {"required", "waivers"}
        if unknown:
            raise ValueError(f"unknown coverage key(s): {sorted(unknown)!r}")
        required = config.get("required", [])
        if not isinstance(required, (list, tuple)) or any(
            not isinstance(item, str) or not item for item in required
        ):
            raise ValueError("coverage.required must be a list of non-empty patterns")
        raw_waivers = config.get("waivers", [])
        if not isinstance(raw_waivers, (list, tuple)):
            raise ValueError("coverage.waivers must be a list")
        waivers: list[CoverageWaiver] = []
        for index, raw in enumerate(raw_waivers):
            if not isinstance(raw, Mapping):
                raise ValueError(f"coverage.waivers[{index}] must be an object")
            missing = [key for key in ("action", "reason", "owner", "expires") if key not in raw]
            if missing:
                raise ValueError(
                    f"coverage.waivers[{index}] missing {', '.join(missing)}"
                )
            for key in ("action", "reason", "owner", "expires"):
                if not isinstance(raw[key], str) or not raw[key]:
                    raise ValueError(f"coverage.waivers[{index}].{key} must be a non-empty string")
            try:
                expires = dt.date.fromisoformat(raw["expires"])
            except ValueError as error:
                raise ValueError(
                    f"coverage.waivers[{index}].expires must be YYYY-MM-DD: {raw['expires']!r}"
                ) from error
            waivers.append(CoverageWaiver(
                action=raw["action"],
                reason=raw["reason"],
                owner=raw["owner"],
                expires=expires,
            ))
        return cls(required=tuple(required), waivers=tuple(waivers))

    def evaluate(
        self,
        actions: Mapping[str, Mapping[str, Any]],
        used: Mapping[str, Iterable[str]],
        *,
        today: dt.date | None = None,
    ) -> dict[str, Any]:
        today = today or dt.date.today()
        required_names: set[str] = {
            name for name, spec in actions.items()
            if spec.get("required")
        }
        unmatched_required: list[str] = []
        for pattern in self.required:
            matched = [name for name in actions if fnmatch.fnmatchcase(name, pattern)]
            if not matched:
                unmatched_required.append(pattern)
            required_names.update(matched)
        uncovered: list[str] = []
        waived: list[dict[str, str]] = []
        expired_waivers = [
            waiver.as_dict() for waiver in self.waivers if waiver.expires < today
        ]
        for name in sorted(required_names):
            if any(True for _flow in used.get(name, ())):
                continue
            matching = [
                waiver for waiver in self.waivers
                if fnmatch.fnmatchcase(name, waiver.action)
            ]
            active = [
                waiver for waiver in matching if waiver.expires >= today
            ]
            if active:
                entry = active[0].as_dict()
                waived.append({**entry, "action": name})
            else:
                uncovered.append(name)
        return {
            "required": sorted(required_names),
            "required_uncovered": uncovered,
            "waived": waived,
            "expired_waivers": expired_waivers,
            "unmatched_required": sorted(unmatched_required),
        }
