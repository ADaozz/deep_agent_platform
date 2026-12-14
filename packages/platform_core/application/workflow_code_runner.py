"""Sandboxed deterministic Python execution for workflow `code` nodes.

Clean Architecture invariant: ZERO imports from SQLAlchemy, FastAPI, or external adapters.
Runs validated user Python code in an isolated subprocess (`python -I`) with a strict
import/builtin whitelist, hard timeout, and JSON-only I/O boundary.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from typing import Any

from packages.platform_core.domain.workflows import UnsafeCodeError, validate_safe_python_code

_CHILD_HARNESS = r"""
import builtins as _bi
import json
import sys

try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
except Exception:
    pass

_ALLOWED_MODULES = {
    "json", "re", "math", "datetime", "collections",
    "itertools", "statistics", "string", "functools", "decimal", "copy",
}

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".", 1)[0]
    if level != 0 or root not in _ALLOWED_MODULES:
        raise ImportError(f"Module {name!r} is not allowed in workflow code node")
    return _bi.__import__(name, globals, locals, fromlist, 0)

_CODE_LOGS = []

def _safe_print(*args, sep=" ", end=""):
    if len(_CODE_LOGS) >= 40:
        return
    line = sep.join(str(a) for a in args) + str(end)
    if line:
        _CODE_LOGS.append(line[:400])

_SAFE_BUILTINS = {
    "__import__": _safe_import,
    "print": _safe_print,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "pow": pow,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "None": None,
    "True": True,
    "False": False,
    "Exception": Exception,
    "ValueError": ValueError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "IndexError": IndexError,
    "ZeroDivisionError": ZeroDivisionError,
}

payload = json.loads(sys.stdin.read())
code_src = payload["code"]
inputs = payload.get("inputs") or {}
nodes = payload.get("nodes") or {}
state = payload.get("state") or {}

ns = {"__builtins__": _SAFE_BUILTINS}
exec(compile(code_src, "<workflow_code>", "exec"), ns, ns)
main_fn = ns.get("main")
if not callable(main_fn):
    raise RuntimeError("Code node must define callable main(inputs, nodes, state)")
result = main_fn(inputs, nodes, state)
sys.stdout.write(json.dumps({"ok": True, "result": result, "logs": _CODE_LOGS}, ensure_ascii=False, default=str))
"""


def execute_safe_python_code(
    code: str,
    *,
    inputs: Mapping[str, Any],
    nodes: Mapping[str, Any],
    state: Mapping[str, Any],
    timeout_seconds: int = 5,
) -> tuple[str, dict[str, Any]]:
    """Validate and execute a deterministic workflow `code` node safely in an isolated subprocess."""
    validate_safe_python_code(code)

    payload = json.dumps(
        {
            "code": code,
            "inputs": dict(inputs),
            "nodes": dict(nodes),
            "state": dict(state),
        },
        ensure_ascii=False,
        default=str,
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _CHILD_HARNESS],
            input=payload,
            capture_output=True,
            text=True,
            timeout=max(1, min(int(timeout_seconds), 15)),
            env={"PYTHONIOENCODING": "utf-8", "LANG": "C.UTF-8"},
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Code node execution timed out after {timeout_seconds}s") from exc

    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "Unknown code execution error").strip().splitlines()
        summary = err_tail[-1] if err_tail else "Code node execution failed"
        raise RuntimeError(f"Code node failed: {summary[:300]}")

    raw_out = (proc.stdout or "").strip()
    if not raw_out:
        return "", {}
    try:
        envelope = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Code node returned non-JSON stdout: {raw_out[:200]}") from exc

    result = envelope.get("result")
    raw_logs = envelope.get("logs")
    stdout_logs = [str(line)[:400] for line in raw_logs[:40]] if isinstance(raw_logs, list) else []
    if isinstance(result, dict):
        out_text = (
            str(result["output"])
            if "output" in result and result["output"] is not None
            else json.dumps(result, ensure_ascii=False)
        )
        out_dict = dict(result)
        if stdout_logs:
            out_dict["_stdout_logs"] = stdout_logs
        return out_text, out_dict
    if result is None:
        return "", ({"_stdout_logs": stdout_logs} if stdout_logs else {})
    out_dict = {"result": result}
    if stdout_logs:
        out_dict["_stdout_logs"] = stdout_logs
    return str(result), out_dict


__all__ = ["UnsafeCodeError", "execute_safe_python_code"]
