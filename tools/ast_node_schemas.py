"""Pure-stdlib AST extractor for H3C ComfyUI V3 node `define_schema()` contracts.

Shared by `tests/test_workflow_schema_guardrail.py`, `tools/sync_wizard_catalog.py`,
and `tests/python/test_wizard_catalog.py`.

Must NEVER import ComfyUI, `torch`, `folder_paths`, `av`, or any third-party package.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
H3C_DIR = ROOT / "h3_continuity"
EXTENSION_PATH = H3C_DIR / "extension.py"

WIDGET_INPUT_KINDS = {"String", "Int", "Float", "Boolean", "Combo"}
CONTROL_AFTER_GENERATE_OPTIONS = ("fixed", "increment", "decrement", "randomize")
SEED_WIDGET_NAMES = {"seed", "noise_seed"}

_IO_NAMESPACE_NAMES = ("io", "_comfy_io")
_UNRESOLVED = object()

_KIND_TO_TYPE: dict[str, str] = {
    "AnyType": "ANY",
    "Audio": "AUDIO",
    "Boolean": "BOOLEAN",
    "Clip": "CLIP",
    "Combo": "COMBO",
    "Conditioning": "CONDITIONING",
    "Float": "FLOAT",
    "Image": "IMAGE",
    "Int": "INT",
    "Latent": "LATENT",
    "Mask": "MASK",
    "Model": "MODEL",
    "Sigmas": "SIGMAS",
    "String": "STRING",
    "Vae": "VAE",
}

_TYPE_TO_DEFAULT_OUTPUT_NAME: dict[str, str] = {
    "H3C_SEGMENT": "segment",
    "H3C_SEQUENCE": "sequence",
    "H3C_STILL_RECIPE": "still_recipe",
    "H3C_STORY": "story",
}


@dataclass(frozen=True)
class WidgetSpec:
    name: str
    kind: str
    options: tuple[str, ...] | None = None


@dataclass(frozen=True)
class InputSpec:
    name: str
    type: str
    kind: str
    optional: bool = False
    advanced: bool = False
    lazy: bool = False
    force_input: bool = False
    control_after_generate: bool | None = None
    has_default: bool = False
    default: Any = None
    options: tuple[str, ...] | None = None
    dynamic_options: str | None = None
    tooltip: str | None = None


@dataclass(frozen=True)
class OutputSpec:
    name: str
    type: str
    optional: bool = False
    advanced: bool = False
    lazy: bool = False


@dataclass(frozen=True)
class NodeSchemaSpec:
    id: str
    display_name: str
    module: str
    is_output_node: bool
    is_deprecated: bool
    is_dev_only: bool
    inputs: tuple[InputSpec, ...]
    outputs: tuple[OutputSpec, ...]

    def widget_specs(self) -> list[WidgetSpec]:
        widgets: list[WidgetSpec] = []
        for inp in self.inputs:
            if inp.kind not in WIDGET_INPUT_KINDS or inp.force_input:
                continue
            widgets.append(WidgetSpec(name=inp.name, kind=inp.kind, options=inp.options))
            if inp.kind == "Int":
                has_cag = (inp.control_after_generate is True) or (
                    inp.name in SEED_WIDGET_NAMES and inp.control_after_generate is not False
                )
                if has_cag:
                    widgets.append(
                        WidgetSpec(
                            name="control_after_generate",
                            kind="Combo",
                            options=CONTROL_AFTER_GENERATE_OPTIONS,
                        )
                    )
        return widgets


@dataclass(frozen=True)
class _CustomTypeMarker:
    type_name: str


# ComfyUI core node schemas unpacked by H3C wrapper nodes (cannot be parsed from this repo's AST alone;
# verified live by test_runtime_schemas_match_ast_extractor when ComfyUI is installed).
# Mirrors `h3_continuity/still_nodes.py:_fallback_still_conditioning_inputs()`.
EXTERNAL_NATIVE_INPUTS: dict[str, tuple[InputSpec, ...]] = {
    "MiniMaxH3ReferenceToVideo": (
        InputSpec("clip", "CLIP", "Clip"),
        InputSpec("prompt", "STRING", "String", has_default=True, default=""),
        InputSpec("width", "INT", "Int", has_default=True, default=1024),
        InputSpec("height", "INT", "Int", has_default=True, default=576),
        InputSpec("length", "INT", "Int", has_default=True, default=124),
        InputSpec(
            "ref_image_size",
            "COMBO",
            "Combo",
            optional=True,
            has_default=True,
            default="match",
            options=("match", "max"),
        ),
        InputSpec("vae", "VAE", "Vae", optional=True),
        InputSpec("audio_vae", "VAE", "Vae", optional=True),
        InputSpec("ref_images", "IMAGE[]", "Autogrow", optional=True),
        InputSpec("ref_videos", "IMAGE[]", "Autogrow", optional=True),
        InputSpec("ref_video_audios", "AUDIO[]", "Autogrow", optional=True),
        InputSpec("ref_audios", "AUDIO[]", "Autogrow", optional=True),
    ),
}

EXTERNAL_NATIVE_WIDGETS: dict[str, list[WidgetSpec]] = {
    native_name: [
        WidgetSpec(name=inp.name, kind=inp.kind, options=inp.options)
        for inp in inputs
        if inp.kind in WIDGET_INPUT_KINDS and not inp.force_input
    ]
    for native_name, inputs in EXTERNAL_NATIVE_INPUTS.items()
}


def _module_file_for(rel_module: str, base_dir: Path = H3C_DIR) -> Path | None:
    parts = rel_module.split(".")
    candidate = base_dir.joinpath(*parts).with_suffix(".py")
    if candidate.is_file():
        return candidate
    pkg_init = base_dir.joinpath(*parts) / "__init__.py"
    if pkg_init.is_file():
        return pkg_init
    return None


def _iter_module_statements(stmts: list[ast.stmt]) -> list[ast.stmt]:
    """Flatten top-level statements, descending into simple `if`/`try` guards (e.g. `if _HAS_COMFY_API:`)."""
    flat: list[ast.stmt] = []
    for stmt in stmts:
        flat.append(stmt)
        if isinstance(stmt, ast.If):
            flat.extend(_iter_module_statements(stmt.body))
        elif isinstance(stmt, ast.Try):
            flat.extend(_iter_module_statements(stmt.body))
    return flat


class _AstModuleCache:
    """Pure-stdlib AST constant resolver for h3_continuity modules."""

    def __init__(self) -> None:
        self._trees: dict[Path, ast.Module] = {}
        self._envs: dict[Path, dict[str, Any]] = {}
        self._imports: dict[Path, dict[str, Path]] = {}

    def parse(self, path: Path) -> ast.Module:
        tree = self._trees.get(path)
        if tree is None:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            self._trees[path] = tree
        return tree

    def apply_import_from(
        self,
        stmt: ast.ImportFrom,
        base_dir: Path,
        env: dict[str, Any],
        sibling_modules: dict[str, Path],
    ) -> None:
        if stmt.level < 1:
            return
        rel_base = base_dir
        for _ in range(stmt.level - 1):
            rel_base = rel_base.parent
        if stmt.module is None:
            for alias in stmt.names:
                target = _module_file_for(alias.name, rel_base)
                if target is not None:
                    sibling_modules[alias.asname or alias.name] = target
        else:
            target = _module_file_for(stmt.module, rel_base)
            if target is not None:
                target_env = self.module_env(target)
                for alias in stmt.names:
                    if alias.name in target_env:
                        env[alias.asname or alias.name] = target_env[alias.name]

    def module_env(self, path: Path) -> dict[str, Any]:
        if path in self._envs:
            return self._envs[path]
        env: dict[str, Any] = {}
        sibling_modules: dict[str, Path] = {}
        self._envs[path] = env
        self._imports[path] = sibling_modules

        tree = self.parse(path)
        base_dir = path.parent

        for stmt in _iter_module_statements(tree.body):
            if isinstance(stmt, ast.ImportFrom) and stmt.level >= 1:
                self.apply_import_from(stmt, base_dir, env, sibling_modules)
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                val = self.eval_expr(stmt.value, path, env)
                if val is not _UNRESOLVED:
                    env[stmt.targets[0].id] = val
            elif (
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.value is not None
            ):
                val = self.eval_expr(stmt.value, path, env)
                if val is not _UNRESOLVED:
                    env[stmt.target.id] = val
        return env

    def eval_expr(self, node: ast.AST, path: Path, env: dict[str, Any]) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.JoinedStr):
            parts: list[str] = []
            for value in node.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    parts.append(value.value)
                elif isinstance(value, ast.FormattedValue) and value.format_spec is None and value.conversion == -1:
                    val = self.eval_expr(value.value, path, env)
                    if val is _UNRESOLVED:
                        return _UNRESOLVED
                    parts.append(str(val))
                else:
                    return _UNRESOLVED
            return "".join(parts)
        if isinstance(node, ast.UnaryOp):
            operand = self.eval_expr(node.operand, path, env)
            if operand is _UNRESOLVED:
                return _UNRESOLVED
            if isinstance(node.op, ast.USub) and isinstance(operand, (int, float)) and not isinstance(operand, bool):
                return -operand
            if isinstance(node.op, ast.UAdd) and isinstance(operand, (int, float)) and not isinstance(operand, bool):
                return +operand
            return _UNRESOLVED
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.eval_expr(node.left, path, env)
            right = self.eval_expr(node.right, path, env)
            if left is _UNRESOLVED or right is _UNRESOLVED:
                return _UNRESOLVED
            if type(left) is type(right) and isinstance(left, (str, list, tuple, int, float)):
                return left + right
            return _UNRESOLVED
        if isinstance(node, ast.Name):
            return env.get(node.id, _UNRESOLVED)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            sibling_modules = self._imports.get(path, {})
            mod_path = sibling_modules.get(node.value.id)
            if mod_path is not None:
                return self.module_env(mod_path).get(node.attr, _UNRESOLVED)
            return _UNRESOLVED
        if isinstance(node, (ast.List, ast.Tuple)):
            out: list[Any] = []
            for elt in node.elts:
                if isinstance(elt, ast.Starred):
                    starred_val = self.eval_expr(elt.value, path, env)
                    if isinstance(starred_val, dict):
                        out.extend(starred_val.keys())
                    elif isinstance(starred_val, (list, tuple)):
                        out.extend(starred_val)
                    else:
                        return _UNRESOLVED
                else:
                    val = self.eval_expr(elt, path, env)
                    if val is _UNRESOLVED:
                        return _UNRESOLVED
                    out.append(val)
            return tuple(out) if isinstance(node, ast.Tuple) else out
        if isinstance(node, ast.Dict):
            out_dict: dict[Any, Any] = {}
            for k_node, v_node in zip(node.keys, node.values):
                if k_node is None:
                    return _UNRESOLVED
                k = self.eval_expr(k_node, path, env)
                v = self.eval_expr(v_node, path, env)
                if k is _UNRESOLVED:
                    return _UNRESOLVED
                out_dict[k] = None if v is _UNRESOLVED else v
            return out_dict
        if isinstance(node, ast.DictComp) and len(node.generators) == 1 and not node.generators[0].ifs:
            gen = node.generators[0]
            iterable = self.eval_expr(gen.iter, path, env)
            if not isinstance(iterable, (list, tuple)):
                return _UNRESOLVED
            out_comp: dict[Any, Any] = {}
            for item in iterable:
                loop_env = dict(env)
                if isinstance(gen.target, ast.Name):
                    loop_env[gen.target.id] = item
                elif isinstance(gen.target, (ast.Tuple, ast.List)) and isinstance(item, (tuple, list)):
                    if len(gen.target.elts) != len(item) or not all(isinstance(t, ast.Name) for t in gen.target.elts):
                        return _UNRESOLVED
                    for t, v in zip(gen.target.elts, item):
                        assert isinstance(t, ast.Name)
                        loop_env[t.id] = v
                else:
                    return _UNRESOLVED
                k = self.eval_expr(node.key, path, loop_env)
                v = self.eval_expr(node.value, path, loop_env)
                if k is _UNRESOLVED:
                    return _UNRESOLVED
                out_comp[k] = None if v is _UNRESOLVED else v
            return out_comp
        if isinstance(node, ast.Subscript):
            container = self.eval_expr(node.value, path, env)
            key = self.eval_expr(node.slice, path, env)
            if container is _UNRESOLVED or key is _UNRESOLVED:
                return _UNRESOLVED
            try:
                return container[key]
            except (KeyError, IndexError, TypeError):
                return _UNRESOLVED
        if isinstance(node, ast.Call):
            # Support `io.Custom("TYPE_NAME")` / `_comfy_io.Custom("TYPE_NAME")`
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "Custom"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in _IO_NAMESPACE_NAMES
                and len(node.args) == 1
            ):
                custom_name = self.eval_expr(node.args[0], path, env)
                if isinstance(custom_name, str):
                    return _CustomTypeMarker(custom_name)
            # Support `<dict>.keys()` and `<dict>.items()`
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in ("keys", "items")
                and not node.args
                and not node.keywords
            ):
                target = self.eval_expr(node.func.value, path, env)
                if isinstance(target, dict):
                    return list(target.keys()) if node.func.attr == "keys" else list(target.items())
                return _UNRESOLVED
            # Support `list(...)` / `tuple(...)`
            if isinstance(node.func, ast.Name) and node.func.id in ("list", "tuple"):
                if len(node.args) == 1 and not node.keywords:
                    arg = self.eval_expr(node.args[0], path, env)
                    if isinstance(arg, dict):
                        items = list(arg.keys())
                    elif isinstance(arg, (list, tuple)):
                        items = list(arg)
                    else:
                        return _UNRESOLVED
                    return tuple(items) if node.func.id == "tuple" else items
        return _UNRESOLVED


def _kwarg_node(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _resolve_io_type_expr(
    expr: ast.AST,
    path: Path,
    env: dict[str, Any],
    cache: _AstModuleCache,
) -> tuple[str, str] | None:
    """Return `(kind, type_str)` for an `io.<Kind>`, `io.Custom("X")`, or bound custom-type expression."""
    # `io.<Kind>` or `_comfy_io.<Kind>`
    if (
        isinstance(expr, ast.Attribute)
        and isinstance(expr.value, ast.Name)
        and expr.value.id in _IO_NAMESPACE_NAMES
    ):
        kind = expr.attr
        if kind == "Autogrow":
            return ("Autogrow", "AUTOGROW")
        type_str = _KIND_TO_TYPE.get(kind, kind.upper())
        return (kind, type_str)

    # Inline `io.Custom("TYPE_NAME")` or bound custom type (`SegmentType`, `continuity.SegmentType`, etc.)
    resolved = cache.eval_expr(expr, path, env)
    if isinstance(resolved, _CustomTypeMarker):
        return ("Custom", resolved.type_name)
    return None


def _extract_autogrow_inner_type(
    call: ast.Call,
    path: Path,
    env: dict[str, Any],
    cache: _AstModuleCache,
) -> str:
    template_node = _kwarg_node(call, "template")
    if template_node is None and len(call.args) >= 2:
        template_node = call.args[1]
    if isinstance(template_node, ast.Call) and template_node.args:
        inner_call = template_node.args[0]
        if (
            isinstance(inner_call, ast.Call)
            and isinstance(inner_call.func, ast.Attribute)
            and inner_call.func.attr == "Input"
        ):
            resolved = _resolve_io_type_expr(inner_call.func.value, path, env, cache)
            if resolved is not None:
                return f"{resolved[1]}[]"
    return "ANY[]"


def _is_dynamic_model_options_expr(opts_node: ast.AST) -> bool:
    """Detect runtime filesystem-scanned model lists (e.g. `installed(...)`, `_options(...)`, `enhancers()`)."""
    for sub in ast.walk(opts_node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name):
            if sub.func.id in ("installed", "_options", "enhancers"):
                return True
    return False


def _extract_input_spec(
    call: ast.Call,
    cls_name: str,
    path: Path,
    env: dict[str, Any],
    cache: _AstModuleCache,
) -> InputSpec:
    if not (isinstance(call.func, ast.Attribute) and call.func.attr == "Input"):
        raise ValueError(f"Unsupported input call in {cls_name}.define_schema() ({path}:{call.lineno})")

    resolved_type = _resolve_io_type_expr(call.func.value, path, env, cache)
    if resolved_type is None:
        raise ValueError(
            f"Could not resolve input type `{ast.unparse(call.func.value)}` in {cls_name} ({path}:{call.lineno})"
        )
    kind, type_str = resolved_type

    name_node = call.args[0] if call.args else _kwarg_node(call, "id") or _kwarg_node(call, "name")
    if name_node is None:
        raise ValueError(f"Could not determine input name in {cls_name} ({path}:{call.lineno})")
    name = cache.eval_expr(name_node, path, env)
    if not isinstance(name, str):
        raise ValueError(
            f"Non-string input name {name!r} (`{ast.unparse(name_node)}`) in {cls_name} ({path}:{call.lineno})"
        )

    if kind == "Autogrow":
        type_str = _extract_autogrow_inner_type(call, path, env, cache)

    optional_node = _kwarg_node(call, "optional")
    optional = bool(cache.eval_expr(optional_node, path, env) is True) if optional_node is not None else False

    advanced_node = _kwarg_node(call, "advanced")
    advanced = bool(cache.eval_expr(advanced_node, path, env) is True) if advanced_node is not None else False

    lazy_node = _kwarg_node(call, "lazy")
    lazy = bool(cache.eval_expr(lazy_node, path, env) is True) if lazy_node is not None else False

    force_input_node = _kwarg_node(call, "force_input")
    force_input = (
        bool(cache.eval_expr(force_input_node, path, env) is True) if force_input_node is not None else False
    )

    control_after_generate: bool | None = None
    if kind == "Int":
        cag_node = _kwarg_node(call, "control_after_generate")
        if cag_node is not None:
            cag_val = cache.eval_expr(cag_node, path, env)
            if isinstance(cag_val, bool):
                control_after_generate = cag_val

    has_default = False
    default_val: Any = None
    default_node = _kwarg_node(call, "default")
    if default_node is not None:
        resolved_default = cache.eval_expr(default_node, path, env)
        if resolved_default is _UNRESOLVED:
            raise ValueError(
                f"Unresolved default expression `{ast.unparse(default_node)}` for "
                f"{cls_name}.{name} ({path}:{call.lineno})"
            )
        has_default = True
        default_val = resolved_default

    options: tuple[str, ...] | None = None
    dynamic_options: str | None = None
    if kind == "Combo":
        opts_node = _kwarg_node(call, "options")
        if opts_node is None and len(call.args) >= 2:
            opts_node = call.args[1]
        if opts_node is not None:
            resolved_opts = cache.eval_expr(opts_node, path, env)
            if isinstance(resolved_opts, (list, tuple)) and all(isinstance(o, str) for o in resolved_opts):
                options = tuple(resolved_opts)
            elif _is_dynamic_model_options_expr(opts_node):
                dynamic_options = "(installed models)"

    tooltip: str | None = None
    tooltip_node = _kwarg_node(call, "tooltip")
    if tooltip_node is not None:
        resolved_tooltip = cache.eval_expr(tooltip_node, path, env)
        if isinstance(resolved_tooltip, str) and resolved_tooltip:
            tooltip = resolved_tooltip

    return InputSpec(
        name=name,
        type=type_str,
        kind=kind,
        optional=optional,
        advanced=advanced,
        lazy=lazy,
        force_input=force_input,
        control_after_generate=control_after_generate,
        has_default=has_default,
        default=default_val,
        options=options,
        dynamic_options=dynamic_options,
        tooltip=tooltip,
    )


def _extract_output_spec(
    call: ast.Call,
    cls_name: str,
    path: Path,
    env: dict[str, Any],
    cache: _AstModuleCache,
) -> OutputSpec:
    if not (isinstance(call.func, ast.Attribute) and call.func.attr == "Output"):
        raise ValueError(f"Unsupported output call in {cls_name}.define_schema() ({path}:{call.lineno})")

    resolved_type = _resolve_io_type_expr(call.func.value, path, env, cache)
    if resolved_type is None:
        raise ValueError(
            f"Could not resolve output type `{ast.unparse(call.func.value)}` in {cls_name} ({path}:{call.lineno})"
        )
    _kind, type_str = resolved_type

    name_node = _kwarg_node(call, "display_name") or (call.args[0] if call.args else None) or _kwarg_node(call, "id")
    if name_node is not None:
        name_val = cache.eval_expr(name_node, path, env)
        if not isinstance(name_val, str):
            raise ValueError(
                f"Non-string output name {name_val!r} (`{ast.unparse(name_node)}`) in {cls_name} ({path}:{call.lineno})"
            )
        name = name_val
    else:
        name = _TYPE_TO_DEFAULT_OUTPUT_NAME.get(type_str, type_str.lower())

    return OutputSpec(name=name, type=type_str, optional=False, advanced=False, lazy=False)


def _discover_extension_node_sources() -> dict[str, Path]:
    tree = ast.parse(EXTENSION_PATH.read_text(encoding="utf-8"), filename=str(EXTENSION_PATH))
    imported: dict[str, Path] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.level == 1 and stmt.module:
            mod_path = _module_file_for(stmt.module, H3C_DIR)
            if mod_path is not None:
                for alias in stmt.names:
                    imported[alias.asname or alias.name] = mod_path

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "H3ContinuityExtension":
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "get_node_list":
                    for stmt in item.body:
                        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.List):
                            names = [elt.id for elt in stmt.value.elts if isinstance(elt, ast.Name)]
                            missing = [n for n in names if n not in imported]
                            if missing:
                                raise AssertionError(f"Could not resolve source module for nodes: {missing}")
                            return {n: imported[n] for n in names}
    raise AssertionError("Could not locate H3ContinuityExtension.get_node_list() in h3_continuity/extension.py")


def _extract_node_schema_ast(cls_name: str, path: Path, cache: _AstModuleCache) -> NodeSchemaSpec:
    tree = cache.parse(path)
    env = cache.module_env(path)
    rel_module = path.relative_to(ROOT).as_posix()

    for node in ast.walk(tree):
        if not (isinstance(node, ast.ClassDef) and node.name == cls_name):
            continue
        for item in node.body:
            if not (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "define_schema"):
                continue

            # Track local `native = ...<NativeNode>.define_schema()` bindings (e.g. H3C_StillConditioning),
            # local relative imports (e.g. `from . import continuity_stg`), and resolvable local constants.
            native_bindings: dict[str, str] = {}
            local_env = dict(env)
            sibling_modules = cache._imports.setdefault(path, {})
            for stmt in item.body:
                if isinstance(stmt, ast.ImportFrom) and stmt.level >= 1:
                    cache.apply_import_from(stmt, path.parent, local_env, sibling_modules)
                elif (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                ):
                    target_name = stmt.targets[0].id
                    if (
                        isinstance(stmt.value, ast.Call)
                        and isinstance(stmt.value.func, ast.Attribute)
                        and stmt.value.func.attr == "define_schema"
                        and isinstance(stmt.value.func.value, ast.Attribute)
                    ):
                        native_bindings[target_name] = stmt.value.func.value.attr
                    else:
                        val = cache.eval_expr(stmt.value, path, local_env)
                        if val is not _UNRESOLVED:
                            local_env[target_name] = val

            for stmt in item.body:
                if not (isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Call)):
                    continue
                schema_call = stmt.value

                node_id_node = _kwarg_node(schema_call, "node_id")
                node_id = (
                    cache.eval_expr(node_id_node, path, local_env)
                    if node_id_node is not None
                    else cls_name
                )
                if not isinstance(node_id, str):
                    node_id = cls_name

                display_name_node = _kwarg_node(schema_call, "display_name")
                display_name = (
                    cache.eval_expr(display_name_node, path, local_env)
                    if display_name_node is not None
                    else node_id
                )
                if not isinstance(display_name, str):
                    display_name = node_id

                is_output_node = bool(
                    (n := _kwarg_node(schema_call, "is_output_node")) is not None
                    and cache.eval_expr(n, path, local_env) is True
                )
                is_deprecated = bool(
                    (n := _kwarg_node(schema_call, "is_deprecated")) is not None
                    and cache.eval_expr(n, path, local_env) is True
                )
                is_dev_only = bool(
                    (n := _kwarg_node(schema_call, "is_dev_only")) is not None
                    and cache.eval_expr(n, path, local_env) is True
                )

                inputs: list[InputSpec] = []
                inputs_node = _kwarg_node(schema_call, "inputs")
                if inputs_node is not None:
                    if not isinstance(inputs_node, (ast.List, ast.Tuple)):
                        raise AssertionError(
                            f"Unsupported inputs expression in {cls_name}.define_schema() ({path})"
                        )
                    for elt in inputs_node.elts:
                        if isinstance(elt, ast.Call):
                            inputs.append(_extract_input_spec(elt, cls_name, path, local_env, cache))
                        elif isinstance(elt, ast.Starred):
                            starred = elt.value
                            if (
                                isinstance(starred, ast.ListComp)
                                and len(starred.generators) == 1
                                and isinstance(starred.generators[0].target, ast.Name)
                                and isinstance(starred.elt, ast.Call)
                            ):
                                gen = starred.generators[0]
                                iterable = cache.eval_expr(gen.iter, path, local_env)
                                if isinstance(iterable, dict):
                                    seq = list(iterable.keys())
                                elif isinstance(iterable, (list, tuple)):
                                    seq = list(iterable)
                                else:
                                    raise AssertionError(
                                        f"Could not evaluate starred list comprehension iterable in {cls_name} ({path})"
                                    )
                                for val in seq:
                                    loop_env = {**local_env, gen.target.id: val}
                                    inputs.append(_extract_input_spec(starred.elt, cls_name, path, loop_env, cache))
                            elif (
                                isinstance(starred, ast.Attribute)
                                and starred.attr == "inputs"
                                and isinstance(starred.value, ast.Name)
                                and starred.value.id in native_bindings
                            ):
                                native_name = native_bindings[starred.value.id]
                                if native_name not in EXTERNAL_NATIVE_INPUTS:
                                    raise AssertionError(
                                        f"Unknown external native schema {native_name!r} unpacked by {cls_name}"
                                    )
                                inputs.extend(EXTERNAL_NATIVE_INPUTS[native_name])
                            else:
                                raise AssertionError(
                                    f"Unsupported starred input in {cls_name}.define_schema() ({path})"
                                )

                outputs: list[OutputSpec] = []
                outputs_node = _kwarg_node(schema_call, "outputs")
                if outputs_node is not None:
                    if not isinstance(outputs_node, (ast.List, ast.Tuple)):
                        raise AssertionError(
                            f"Unsupported outputs expression in {cls_name}.define_schema() ({path})"
                        )
                    for elt in outputs_node.elts:
                        if isinstance(elt, ast.Call):
                            outputs.append(_extract_output_spec(elt, cls_name, path, local_env, cache))
                        else:
                            raise AssertionError(
                                f"Unsupported output element in {cls_name}.define_schema() ({path})"
                            )

                return NodeSchemaSpec(
                    id=node_id,
                    display_name=display_name,
                    module=rel_module,
                    is_output_node=is_output_node,
                    is_deprecated=is_deprecated,
                    is_dev_only=is_dev_only,
                    inputs=tuple(inputs),
                    outputs=tuple(outputs),
                )

    raise AssertionError(f"Could not locate {cls_name}.define_schema() in {path}")


def discover_ast_node_schemas() -> dict[str, NodeSchemaSpec]:
    """Parse every registered `H3C_*` node's full `define_schema()` contract via pure-stdlib AST."""
    cache = _AstModuleCache()
    node_sources = _discover_extension_node_sources()
    return {
        cls_name: _extract_node_schema_ast(cls_name, path, cache)
        for cls_name, path in sorted(node_sources.items())
    }


def discover_ast_widget_schemas() -> dict[str, list[WidgetSpec]]:
    """Return ordered widget specs (including implicit `control_after_generate`) for every registered node."""
    return {
        cls_name: schema.widget_specs()
        for cls_name, schema in discover_ast_node_schemas().items()
    }
