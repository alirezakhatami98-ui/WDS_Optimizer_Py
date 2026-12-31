"""Read plugin metadata and the ``run`` signature without executing anything.

Conservative on purpose: whenever the source could give these names a value
that cannot be read off the syntax tree, the answer is "cannot tell", and the
caller must ask before running the file. Nothing here grants trust; after
approval the Worker inspects the real module again and that result is what
gets validated and registered for execution.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Optional

_NAMES = ("ALGORITHM_META", "run")
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _module_scope_nodes(tree: ast.Module):
    """Every node outside function and class bodies (defs are yielded)."""
    pending = list(tree.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPES):
            pending.extend(ast.iter_child_nodes(node))


def _meta_target(node: ast.stmt) -> Optional[ast.Name]:
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        target = node.target
    else:
        return None
    if isinstance(target, ast.Name) and target.id == "ALGORITHM_META":
        return target
    return None


def _run_info(function: ast.FunctionDef) -> dict:
    args = function.args
    positional_only = [a.arg for a in args.posonlyargs]
    positional = positional_only + [a.arg for a in args.args]
    names = list(positional)
    if args.vararg:
        names.append(args.vararg.arg)
    names += [a.arg for a in args.kwonlyargs]
    if args.kwarg:
        names.append(args.kwarg.arg)
    return {
        "introspectable": True,
        "positional": len(positional),
        "has_var_kw": args.kwarg is not None,
        "names": names,
        "positional_only": positional_only,
    }


def static_inspect(source: bytes, filename: str = "<plugin>") -> Optional[dict]:
    """Return the same shape as the Worker's inspection, or ``None``."""
    try:
        tree = ast.parse(source, filename=Path(filename).name)
        absent = _plainly_absent(source, tree)
        if absent:
            return {"ok": False, "error": f"missing {absent}"}
        return _read(tree)
    except SyntaxError as exc:
        return {"ok": False,
                "error": f"Syntax error at line {exc.lineno}: {exc.msg}"}
    except (ValueError, TypeError, RecursionError, MemoryError):
        return None


def _plainly_absent(source: bytes, tree: ast.Module) -> Optional[str]:
    """A file that never mentions a required name is rejected, not run."""
    if any(isinstance(node, ast.ImportFrom)
           and any(a.name == "*" for a in node.names)
           for node in ast.walk(tree)):
        return None
    if b"ALGORITHM_META" not in source:
        return "ALGORITHM_META dictionary"
    return None


def _read(tree: ast.Module) -> Optional[dict]:
    literals = [n for n in tree.body if _meta_target(n) is not None]
    functions = [n for n in tree.body
                 if isinstance(n, ast.FunctionDef) and n.name == "run"]
    if len(literals) != 1 or len(functions) != 1:
        return None
    if functions[0].decorator_list:
        return None

    target = _meta_target(literals[0])
    for node in ast.walk(tree):
        # Any other mention of the metadata could change it.
        if (isinstance(node, ast.Name) and node.id == "ALGORITHM_META"
                and node is not target):
            return None
        if isinstance(node, ast.Global) and set(node.names) & set(_NAMES):
            return None
    for node in _module_scope_nodes(tree):
        if isinstance(node, ast.Name):
            if node.id == "run" and not isinstance(node.ctx, ast.Load):
                return None
            if node.id in ("globals", "exec", "eval", "setattr"):
                return None
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound = {a.asname or a.name.split(".")[0] for a in node.names}
            if bound & {*_NAMES, "*"}:
                return None
        elif (isinstance(node, (*_SCOPES[:3],))
              and node is not functions[0] and node.name in _NAMES):
            return None

    meta = ast.literal_eval(literals[0].value)
    if not isinstance(meta, dict):
        return None
    meta = json.loads(json.dumps(meta))  # plain JSON types, as the Worker sends
    return {
        "ok": True,
        "has_meta": True,
        "meta": meta,
        "has_run": True,
        "run_info": _run_info(functions[0]),
        "inspection_api_version": 2 if meta.get("api_version") == 2 else 1,
    }
