"""DesignWithPPA checkpoint coverage used by its verification gates."""

from __future__ import annotations

import inspect
from collections import defaultdict
from toffee import Bin, CoverGroup, CoverGroupDef, CoverPointDef


def test_source_key(function):
    """Identify a test function by absolute source path, line range and qualified name."""
    function = inspect.unwrap(function)
    lines, start = inspect.getsourcelines(function)
    name = function.__qualname__.split(".<locals>.")[-1].replace(".", "::")
    return f"{inspect.getsourcefile(function)}:{start}-{start + len(lines) - 1}::{name}"


class CovGroup:
    """Sample named checkpoint predicates using Toffee 2 counters."""

    def __init__(self, name):
        """Create one functional group before declaring its points."""
        self.name = name
        self.points = {}
        self.marks = defaultdict(set)
        self.runtime = None

    def add_watch_point(self, target, bins, name):
        """Bind each named checkpoint predicate to its observation target."""
        if name in self.points or self.runtime is not None:
            raise ValueError(f"Cannot declare coverage point {self.name}/{name} twice or after sampling")
        if not bins or any(not callable(predicate) for predicate in bins.values()):
            raise ValueError(f"Coverage point {self.name}/{name} requires named predicates")
        self.points[name] = (target, dict(bins))
        return self

    def mark_function(self, name, function, bins):
        """Associate a test function with the exact checkpoints it exercises."""
        if not bins or isinstance(bins, str):
            raise ValueError("Pass a nonempty list of checkpoint names to mark_function")
        key = test_source_key(function)
        for checkpoint in bins:
            if checkpoint not in self.points[name][1]:
                raise ValueError(f"Unknown checkpoint {self.name}/{name}/{checkpoint}")
            self.marks[name, checkpoint].add(key)
        return self

    def _runtime(self):
        """Build the immutable Toffee schema once the predicates are declared."""
        if self.runtime is None and self.points:
            names = [f"{point}/{checkpoint}" for point, (_, predicates) in self.points.items()
                     for checkpoint in predicates]
            definitions = tuple(CoverPointDef(name, {"hit": Bin.values(True)}, source=str(index))
                                for index, name in enumerate(names))
            self.runtime = CoverGroup(CoverGroupDef(self.name, definitions), self.name)
        return self.runtime

    def sample(self):
        """Evaluate every CK against the same simulator observation."""
        if runtime := self._runtime():
            values = (bool(predicate(target)) for target, predicates in self.points.values()
                      for predicate in predicates.values())
            values = {str(index): hit for index, hit in enumerate(values)}
            runtime.sample(values, details=False)

    def as_dict(self):
        """Project Toffee counters and UCAgent test associations into the FG/FC/CK report."""
        runtime = self._runtime()
        counts = {point["name"]: point["counts"]["hit"] for point in runtime.report()["points"]} if runtime else {}
        return {
            "name": self.name,
            "points": [
                {
                    "name": point,
                    "bins": [
                        {"name": checkpoint, "hints": counts[f"{point}/{checkpoint}"]}
                        for checkpoint in predicates
                    ],
                    "functions": {
                        checkpoint: sorted(self.marks[point, checkpoint])
                        for checkpoint in predicates if (point, checkpoint) in self.marks
                    },
                }
                for point, (_, predicates) in self.points.items()
            ],
        }

    def clear(self):
        """Reset the counters and associations before reusing a group."""
        # Toffee retains the sampled instance through teardown for its run report.
        self.runtime = None
        self.marks.clear()
