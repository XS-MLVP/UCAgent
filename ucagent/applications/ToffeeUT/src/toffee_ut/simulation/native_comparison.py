"""Observe a managed API call without replacing signal values or re-executing assertions."""

import ast
from collections import deque
import dis
from pathlib import Path
import sys

from toffee import Scoreboard
from toffee.signals import signal_identity


def _covers(node, position):
    """Match source ranges, including multiline calls inside pytest-rewritten asserts."""
    return (position.col_offset is not None and position.end_col_offset is not None
            and (node.lineno, node.col_offset) <= (position.lineno, position.col_offset)
            and (node.end_lineno, node.end_col_offset) >= (position.end_lineno, position.end_col_offset))


_STORES = {dis.opmap[name] for name in ("STORE_FAST", "STORE_NAME", "STORE_DEREF")}


def _names(expr):
    return {node.id for node in ast.walk(expr) if isinstance(node, ast.Name)}


class NativeComparison:
    """Keep the first comparison of a sampled output after driving the same instance."""

    def __init__(self, root, selected):
        self.selected = selected
        self.root = str(Path(root).resolve()) + "/"
        self.pins = {}
        self.accessors = {}
        self.drives = {}
        self.samples = deque(maxlen=64)
        self.sequence = 0
        self.evidence = None
        self.instructions = {}
        self.statements = {}
        self.stores = {}
        self.bindings = {}

    def register(self, dut, identity):
        """Only Picker signals on a registered wrapper can supply drive or sample events."""
        if self.selected and (identity["class"], identity["source"]) != tuple(self.selected[1:]):
            return
        instance = identity["instance"]
        # Picker may package a private copy of xspcomm with a distinct XData class.
        wrapper = sys.modules[type(dut).__module__]
        XData = getattr(getattr(wrapper, "xsp", None), "XData", None)
        if XData is None:
            from xspcomm import XData

        for name, pin in tuple(getattr(dut, "__dict__", {}).items()):
            if not isinstance(pin, XData):
                continue
            self.pins[signal_identity(pin)] = (instance, name, pin.mIOType)
        if self.pins and XData.value.fget.__code__ not in self.accessors:
            for drive, methods in ((True, ("Set", "ImmSet", "SetBytes", "ImmSetBytes")),
                                   (False, ("U", "S", "GetBytes"))):
                for name in methods:
                    method = getattr(XData, name, None)
                    if hasattr(method, "__code__"):
                        self.accessors[method.__code__] = drive
            self.accessors[XData.value.fget.__code__] = False
            self.accessors[XData.value.fset.__code__] = True

    def __enter__(self):
        self.previous = sys.gettrace()
        if self.previous is None:
            # Python 3.12 enables opcode events only if a frame requested them at installation.
            sys._getframe().f_trace_opcodes = True
            sys.settrace(self._trace)
        return self

    def __exit__(self, *exc):
        if self.previous is None:
            sys.settrace(None)
        self.samples.clear()
        self.bindings.clear()

    def _trace(self, frame, event, arg):
        if self.evidence or event != "call":
            return
        code = frame.f_code
        if code in self.accessors:
            frame.f_trace_lines = False
            return self._signal
        if code is Scoreboard.check.__code__:
            caller = frame.f_back
            while caller and not self._in_project(caller):
                caller = caller.f_back
            if caller and self.samples:
                self._compare(caller, "scoreboard")
        elif self._in_project(frame):
            frame.f_trace_lines = False
            frame.f_trace_opcodes = True
            return self._project

    def _signal(self, frame, event, value):
        if event == "exception":
            # An accessor that raised did not complete the requested I/O.
            frame.f_trace = None
            return
        if event == "return" and not self.evidence:
            pin = frame.f_locals["self"]
            owner = self.pins.get(signal_identity(pin))
            if owner is None:
                return
            instance, name, direction = owner
            self.sequence += 1
            if self.accessors[frame.f_code]:
                if direction in (pin.In, pin.InOut):
                    self.drives[instance] = {"instance": instance, "input": name, "drive": self.sequence}
            elif value is not None and direction in (pin.Out, pin.InOut) and instance in self.drives:
                origins = {}
                caller = frame.f_back
                while caller:
                    if self._in_project(caller):
                        origins[caller] = self._position(caller)
                    caller = caller.f_back
                if origins:
                    receipt = {**self.drives[instance], "output": name, "sample": self.sequence}
                    self.samples.append((origins, receipt))
        return self._signal

    def _in_project(self, frame):
        filename = frame.f_code.co_filename
        return filename.startswith(self.root) and not filename.startswith(self.root + "dut/")

    def _position(self, frame):
        code = frame.f_code
        if code not in self.instructions:
            self.instructions[code] = [dis.Positions(*position) for position in code.co_positions()]
            self.stores[code] = {op.offset: op.argval for op in dis.get_instructions(code)
                                 if op.opcode in _STORES}
        return self.instructions[code][frame.f_lasti // 2]

    def _syntax(self, frame):
        filename = frame.f_code.co_filename
        if filename not in self.statements:
            try:
                tree = ast.parse(Path(filename).read_bytes(), filename)
            except (OSError, SyntaxError, ValueError):
                # Generated or unavailable source cannot establish a comparison.
                self.statements[filename] = []
            else:
                self.statements[filename] = [node for node in ast.walk(tree)
                                             if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Assert, ast.Call, ast.Return))]
        return self.statements[filename]

    def _uses_sample(self, frame, expr, origins):
        """Trace an operand to a live read, a local assignment or a helper argument.

        Equal Python objects are insufficient evidence: small integers are interned.
        Never evaluate user expressions a second time.
        """
        if not origins:
            return False
        origin = origins.get(frame)
        names = _names(expr)
        if origin and _covers(expr, origin):
            return True
        if any(self.bindings.get((frame, name)) is origins for name in names):
            return True
        parent = frame.f_back
        if parent and parent in origins:
            position = self._position(parent)
            params = frame.f_code.co_varnames[:frame.f_code.co_argcount]
            for call in self._syntax(parent):
                if isinstance(call, ast.Call) and _covers(call, position):
                    args = dict(zip(params[-len(call.args):], call.args))
                    args.update((kw.arg, kw.value) for kw in call.keywords)
                    if any(self._uses_sample(parent, args[name], origins) for name in names & args.keys()
                           if (frame, name) not in self.bindings):
                        return True
        return False

    def _store(self, frame):
        """Bind the actual assignment, invalidating provenance on a subsequent overwrite."""
        position = self._position(frame)
        name = self.stores[frame.f_code].get(frame.f_lasti)
        if not name or name.startswith("@"):
            return
        for stmt in self._syntax(frame):
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)) or not stmt.value:
                continue
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if any(_covers(target, position) for target in targets):
                source = next((origins for origins, _ in reversed(self.samples)
                               if self._uses_sample(frame, stmt.value, origins)), None)
                self.bindings[frame, name] = source
                return
        self.bindings[frame, name] = None

    def _finish_frame(self, frame):
        """Do not credit an outer helper call for a sample that it discarded."""
        position = self._position(frame)
        returned = next((stmt.value for stmt in self._syntax(frame)
                         if isinstance(stmt, ast.Return) and _covers(stmt, position)), None)
        for origins, _ in self.samples:
            if frame in origins and (not returned or not self._uses_sample(frame, returned, origins)):
                origins.clear()
        for name in frame.f_code.co_varnames:
            self.bindings.pop((frame, name), None)

    def _compare(self, frame, method):
        position = self._position(frame)
        for node in self._syntax(frame):
            if method == "scoreboard" and isinstance(node, ast.Call) and _covers(node, position):
                args = {kw.arg: kw.value for kw in node.keywords}
                if not {"actual", "expected"} <= args.keys():
                    continue
                left, right = args["actual"], args["expected"]
            elif method == "assert" and isinstance(node, ast.Assert) and _covers(node.test, position):
                pair = node.test
                if not isinstance(pair, ast.Compare) or len(pair.comparators) != 1:
                    continue
                left, right = pair.left, pair.comparators[0]
            else:
                continue

            def source(expr):
                return next((receipt for origins, receipt in reversed(self.samples)
                             if self._uses_sample(frame, expr, origins)), None)

            actual, expected = source(left), source(right)
            if method == "assert" and actual is None:
                actual, expected = expected, actual
            if actual and not expected:
                self.evidence = {**actual, "compare": self.sequence + 1, "method": method}
                return

    def _project(self, frame, event, arg):
        """Only executed comparisons in assertions can supply ordinary Python evidence."""
        if self.evidence:
            frame.f_trace_opcodes = False
            return
        if event == "opcode" and self.samples:
            opcode = frame.f_code.co_code[frame.f_lasti]
            if opcode == dis.opmap["COMPARE_OP"]:
                self._compare(frame, "assert")
            elif opcode in _STORES:
                self._store(frame)
        elif (event == "return" and self.samples
              and frame.f_code.co_code[frame.f_lasti] != dis.opmap["YIELD_VALUE"]):
            self._finish_frame(frame)
        return self._project
