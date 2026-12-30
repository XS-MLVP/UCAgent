"""A run is one complete investigation. A/B/C votes and RTL probes are inside it."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True)
class RoundPlan:
    units: tuple[str, ...]
    rounds: int = 1

    def __post_init__(self):
        if type(self.rounds) is not int or self.rounds not in (1, 3):
            raise ValueError("Select 1 normal run or 3 independent repetitions")
        if (
            not self.units
            or not all(
                isinstance(d, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", d) for d in self.units
            )
            or len(set(self.units)) != len(self.units)
        ):
            raise ValueError("Expected distinct DUT directory names")

    @property
    def labels(self):
        return tuple(str(i) for i in range(1, self.rounds + 1))

    @property
    def keys(self):
        return tuple(f"{rnd}/{unit}" for rnd in self.labels for unit in self.units)

    @property
    def payload(self):
        return dict(schema=1, rounds=self.rounds, units=list(self.units), jobs=list(self.keys))

    @property
    def digest(self):
        return sha256(_canonical(self.payload)).hexdigest()

    def register(self, root):
        """Freeze the selection before any task, allowing only byte-identical resumption."""
        path = Path(root) / "rounds.json"
        if path.is_symlink():
            raise ValueError("Linked round manifest")
        if not path.exists():
            if any(
                x.name.isdecimal() or x.name in {"blind.json", "complete.json", "policy.json"}
                for x in path.parent.iterdir()
            ):
                raise ValueError("Never relabel a started or historical run")
            with path.open("xb") as stream:
                stream.write(_canonical(self.payload))
            path.chmod(0o444)
        if path.read_bytes() != _canonical(self.payload):
            raise ValueError("Registered run count or DUT selection changed")
        return self

    @classmethod
    def read(cls, root):
        path = Path(root) / "rounds.json"
        if path.is_symlink():
            raise ValueError("Linked round manifest")
        raw = path.read_bytes()
        obj = json.loads(raw)
        if not isinstance(obj, dict) or not isinstance(obj.get("units"), list):
            raise ValueError("Invalid round manifest")
        result = cls(tuple(obj["units"]), obj.get("rounds"))
        if raw != _canonical(result.payload):
            raise ValueError("Changed round manifest or job selection")
        return result

    def check(self, jobs):
        names = list(jobs)
        if len(names) != len(set(names)) or set(names) != set(self.keys):
            raise ValueError("Incomplete, duplicate or extra round/DUT results")
