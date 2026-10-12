"""A per-evaluator Java calling convention, implemented without a JVM.

Only explicitly registered classes/members are callable. Python reflection is
never exposed to source scripts. Objects and arrays stay in this session;
transport references preserve identity, and overload selection precedes calls.
"""

from __future__ import annotations

import json
import math
import secrets
from dataclasses import dataclass, field
from typing import Any, Callable


class JavaError(Exception):
    def __init__(self, name: str, message: str):
        super().__init__(message)
        self.name = name if "." in name else "java.lang." + name


@dataclass(eq=False)
class JavaObject:
    class_name: str
    value: Any = None


@dataclass(eq=False)
class ScriptObject:
    token: str
    value: Any
    class_name: str | None = None


class JavaArray(list):
    token: str

    def __init__(self, items=(), token=""):
        super().__init__(items)
        self.token = token
        self.changed = None

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if self.changed:
            self.changed(self.token)


@dataclass(frozen=True)
class Overload:
    parameters: tuple[str, ...]
    invoke: Callable
    varargs: bool = False


@dataclass
class JavaClass:
    name: str
    constructors: list[Overload] = field(default_factory=list)
    methods: dict[str, list[Overload]] = field(default_factory=dict)
    statics: dict[str, list[Overload]] = field(default_factory=dict)
    fields: dict[str, Callable] = field(default_factory=dict)
    constants: dict[str, Any] = field(default_factory=dict)
    parents: tuple[str, ...] = ("java.lang.Object",)
    sequence: bool = False
    adapter: str = "python"


def overload(parameters: str, invoke: Callable, *, varargs=False) -> Overload:
    return Overload(tuple(parameters.split()) if parameters else (), invoke, varargs)


class JavaRuntime:
    MAX_OBJECTS = 8192
    MAX_ARRAY_LENGTH = 16 * 1024 * 1024

    def __init__(self):
        self.classes: dict[str, JavaClass] = {}
        self.session = secrets.token_hex(12)
        self.objects: dict[str, JavaObject] = {}
        self.identities: dict[int, str] = {}
        self.arrays: dict[str, JavaArray] = {}
        self.dirty_arrays: set[str] = set()
        self.published_arrays: set[str] = set()
        self.scripts: dict[str, ScriptObject] = {}
        self.class_objects: dict[str, JavaObject] = {}
        self.calls: dict[str, int] = {}
        from .java_classes import register_classes

        register_classes(self)
        # JS adapters use the same class catalogue for class lookup and types,
        # while execution remains on the JS side of the registered adapter.
        for name in (
            "okhttp3.MediaType",
            "okhttp3.RequestBody",
            "okhttp3.Request",
            "okhttp3.Request.Builder",
            "okhttp3.OkHttpClient",
            "okhttp3.Call",
            "okhttp3.Response",
            "okhttp3.ResponseBody",
            "org.jsoup.Jsoup",
            "org.jsoup.nodes.Element",
            "org.jsoup.nodes.Document",
            "org.jsoup.select.Elements",
        ):
            parents = (
                ("org.jsoup.nodes.Element",)
                if name == "org.jsoup.nodes.Document"
                else ("java.lang.Object",)
            )
            self.register(JavaClass(name, parents=parents, adapter="javascript"))

    def register(self, definition: JavaClass):
        if definition.name in self.classes:
            raise ValueError("Duplicate Java class: " + definition.name)
        if definition.name in definition.parents:
            raise ValueError("Java class cannot inherit itself: " + definition.name)
        for members in [
            definition.constructors,
            *definition.methods.values(),
            *definition.statics.values(),
        ]:
            signatures = [(member.parameters, member.varargs) for member in members]
            if len(set(signatures)) != len(signatures):
                raise ValueError("Duplicate Java overload: " + definition.name)
        self.classes[definition.name] = definition

    def manifest(self) -> list[dict]:
        def signatures(methods):
            return {
                name: [
                    {"parameters": list(item.parameters), "varargs": item.varargs}
                    for item in members
                ]
                for name, members in methods.items()
            }

        return [
            {
                "name": spec.name,
                "methods": signatures(spec.methods),
                "statics": signatures(spec.statics),
                "fields": list(spec.fields),
                "constants": self.encode(spec.constants),
                "parents": list(spec.parents),
                "sequence": spec.sequence,
                "adapter": spec.adapter,
                "constructors": [
                    {"parameters": list(item.parameters), "varargs": item.varargs}
                    for item in spec.constructors
                ],
            }
            for spec in self.classes.values()
        ]

    def assignable(self, actual: str, expected: str) -> bool:
        if actual == expected or expected == "java.lang.Object":
            return True
        spec = self.classes.get(actual)
        return bool(
            spec
            and any(
                parent != actual and self.assignable(parent, expected)
                for parent in spec.parents
            )
        )

    def class_object(self, name: str) -> JavaObject:
        if name not in self.classes:
            raise JavaError("ClassNotFoundException", "Unsupported Java class: " + name)
        if name not in self.class_objects:
            self.class_objects[name] = JavaObject("java.lang.Class", name)
        return self.class_objects[name]

    def array(self, items=()) -> JavaArray:
        if len(items) > self.MAX_ARRAY_LENGTH:
            raise JavaError("IllegalArgumentException", "Java array exceeds host limit")
        if len(self.arrays) >= self.MAX_OBJECTS:
            raise JavaError("OutOfMemoryError", "Java array handle limit exceeded")
        token = f"host:{self.session}:{len(self.arrays) + 1}"
        result = JavaArray(items, token)
        self.arrays[token] = result
        result.changed = self.dirty_arrays.add
        self.dirty_arrays.add(token)
        return result

    def encode(self, value):
        if isinstance(value, JavaObject):
            identity = id(value)
            token = self.identities.get(identity)
            if token is None:
                if len(self.objects) >= self.MAX_OBJECTS:
                    raise JavaError(
                        "OutOfMemoryError", "Java object handle limit exceeded"
                    )
                token = f"{self.session}:{len(self.objects) + 1}"
                self.identities[identity] = token
                self.objects[token] = value
            return {"$java": token, "class": value.class_name}
        if isinstance(value, ScriptObject):
            return {"$script": value.token}
        if isinstance(value, JavaArray):
            if (
                value.token in self.published_arrays
                and value.token not in self.dirty_arrays
            ):
                return {"$arrayRef": value.token}
            return {
                "$array": [self.encode(item) for item in value],
                "token": value.token,
            }
        if isinstance(value, (list, tuple)):
            return [self.encode(item) for item in value]
        if isinstance(value, dict):
            return {str(key): self.encode(item) for key, item in value.items()}
        if isinstance(value, int) and abs(value) > 2**53 - 1:
            return {"$long": str(value)}
        if isinstance(value, float) and not math.isfinite(value):
            return {"$number": str(value)}
        return value

    def decode(self, value, depth=0):
        if depth > 64:
            raise JavaError(
                "IllegalArgumentException", "Java argument nesting limit exceeded"
            )
        if isinstance(value, list):
            return [self.decode(item, depth + 1) for item in value]
        if not isinstance(value, dict):
            return value
        if "$java" in value:
            obj = self.objects.get(value["$java"])
            if obj is None:
                raise JavaError(
                    "IllegalArgumentException", "Unknown or foreign Java object handle"
                )
            return obj
        if "$long" in value:
            return int(value["$long"])
        if "$number" in value:
            return float(value["$number"])
        if "$arrayRef" in value:
            if value["$arrayRef"] not in self.arrays:
                raise JavaError(
                    "IllegalArgumentException",
                    "Unknown or foreign Java array reference",
                )
            return self.arrays[value["$arrayRef"]]
        if "$array" in value:
            token = value.get("token", "")
            items = value["$array"]
            if not isinstance(token, str) or not (
                token.startswith("js:") or token in self.arrays
            ):
                raise JavaError("IllegalArgumentException", "Unknown Java array handle")
            if not isinstance(items, list) or len(items) > self.MAX_ARRAY_LENGTH:
                raise JavaError("IllegalArgumentException", "Invalid Java array length")
            if token not in self.arrays:
                if len(self.arrays) >= self.MAX_OBJECTS:
                    raise JavaError(
                        "OutOfMemoryError", "Java array handle limit exceeded"
                    )
                self.arrays[token] = JavaArray(token=token)
                self.arrays[token].changed = self.dirty_arrays.add
            target = self.arrays[token]
            # Install before decoding children, permitting a self reference.
            target[:] = [self.decode(item, depth + 1) for item in items]
            return target
        if "$script" in value:
            token = value["$script"]
            if not isinstance(token, str) or not token.startswith("js:"):
                raise JavaError(
                    "IllegalArgumentException", "Invalid JavaScript object handle"
                )
            if token not in self.scripts:
                if len(self.scripts) >= self.MAX_OBJECTS:
                    raise JavaError(
                        "OutOfMemoryError", "JavaScript object handle limit exceeded"
                    )
                self.scripts[token] = ScriptObject(token, {})
            target = self.scripts[token]
            if (
                value.get("class") in self.classes
                and self.classes[value["class"]].adapter == "javascript"
            ):
                target.class_name = value["class"]
            if "value" in value:
                target.value = self.decode(value["value"], depth + 1)
            return target
        return {key: self.decode(item, depth + 1) for key, item in value.items()}

    def convert(self, value, target):
        """Return (conversion cost, value), or None. Lower costs win."""
        if target == "any":
            return 50, value
        if target in ("Object", "java.lang.Object"):
            return 30, value
        if value is None:
            if target in ("String", "byte[]", "Object[]") or "." in target:
                return 5, None
            return None
        if target == "String":
            if isinstance(value, str):
                return 0, value
            if isinstance(value, JavaObject) and value.class_name == "java.lang.String":
                return 1, value.value
            return None
        if target == "boolean":
            return (0, value) if isinstance(value, bool) else None
        if target in ("byte", "short", "int", "long", "double", "float", "char"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            if target in ("double", "float"):
                return (0 if isinstance(value, float) else 3), float(value)
            if not math.isfinite(value) or int(value) != value:
                return None
            limits = {
                "byte": (-128, 127),
                "short": (-32768, 32767),
                "int": (-(2**31), 2**31 - 1),
                "long": (-(2**63), 2**63 - 1),
                "char": (0, 65535),
            }
            low, high = limits[target]
            if not low <= value <= high:
                return None
            return (
                {"int": 0, "long": 1, "short": 2, "byte": 3, "char": 3}[target],
                int(value),
            )
        if target in ("byte[]", "Object[]"):
            if not isinstance(value, (list, tuple)):
                return None
            if target == "byte[]":
                if any(
                    isinstance(item, bool)
                    or not isinstance(item, (float, int))
                    or not math.isfinite(item)
                    or int(item) != item
                    for item in value
                ):
                    return None
                # Keep the original output-parameter array. Byte coercion is
                # performed by the implementation after overload selection.
            return 2, value
        if isinstance(value, JavaObject) and self.assignable(value.class_name, target):
            return (0 if value.class_name == target else 4), value
        return None

    def resolve(self, members, arguments, label):
        candidates = []
        for member in members:
            fixed = len(member.parameters) - int(member.varargs)
            if (not member.varargs and len(arguments) != fixed) or (
                member.varargs and len(arguments) < fixed
            ):
                continue
            types = member.parameters[:fixed]
            if member.varargs:
                types += (member.parameters[-1],) * (len(arguments) - fixed)
            converted = [
                self.convert(value, target) for value, target in zip(arguments, types)
            ]
            if any(item is None for item in converted):
                continue
            candidates.append(
                (
                    sum(item[0] for item in converted) + (10 if member.varargs else 0),
                    member,
                    [item[1] for item in converted],
                )
            )
        if not candidates:
            signatures = ", ".join(
                "(" + ", ".join(item.parameters) + ")" for item in members
            )
            raise JavaError(
                "NoSuchMethodException",
                f"No matching overload: {label}; supported: {signatures or 'none'}",
            )
        candidates.sort(key=lambda item: item[0])
        if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            raise JavaError("IllegalArgumentException", "Ambiguous overload: " + label)
        return candidates[0][1], candidates[0][2]

    def member(self, class_name, name):
        spec = self.classes[class_name]
        if name in spec.methods:
            return spec.methods[name]
        for parent in spec.parents:
            if parent in self.classes:
                result = self.member(parent, name)
                if result:
                    return result
        return []

    def invoke(self, request):
        action = request.get("action")
        if action == "manifest":
            return self.manifest()
        if action not in ("construct", "static", "call", "get", "adapter"):
            raise JavaError(
                "IllegalArgumentException", "Unsupported bridge action: " + str(action)
            )
        name = request.get("class")
        if name not in self.classes:
            raise JavaError(
                "NoClassDefFoundError", "Unsupported Java class: " + str(name)
            )
        spec = self.classes[name]
        arguments = self.decode(request.get("args", []))
        if not isinstance(arguments, list):
            raise JavaError(
                "IllegalArgumentException", "Bridge arguments must be an array"
            )
        obj = self.decode(request.get("object"))
        method = request.get("method", "")
        if not isinstance(method, str):
            raise JavaError(
                "IllegalArgumentException", "Bridge member name must be a string"
            )
        label = name + "." + ("<init>" if action == "construct" else method)
        if action in ("call", "get") and (
            not isinstance(obj, JavaObject) or not self.assignable(obj.class_name, name)
        ):
            raise JavaError("IllegalArgumentException", "Wrong receiver: " + label)
        self.calls[label] = self.calls.get(label, 0) + 1
        if action == "adapter":
            if spec.adapter != "javascript":
                raise JavaError(
                    "IllegalArgumentException", "Class has no JS adapter: " + name
                )
            return None
        if action == "get":
            getter = spec.fields.get(method)
            if getter is None:
                raise JavaError("NoSuchFieldException", label)
            return getter(self, obj)
        members = (
            spec.constructors
            if action == "construct"
            else (
                spec.statics.get(method, [])
                if action == "static"
                else self.member(name, method)
            )
        )
        member, arguments = self.resolve(members, arguments, label)
        if action in ("construct", "static"):
            return member.invoke(self, *arguments)
        if action == "call":
            return member.invoke(self, obj, *arguments)
        raise JavaError(
            "IllegalArgumentException", "Unsupported bridge action: " + str(action)
        )

    def dispatch(self, payload: str) -> str:
        try:
            request = json.loads(payload)
            if not isinstance(request, dict):
                raise JavaError(
                    "IllegalArgumentException", "Bridge request must be an object"
                )
            for snapshot in request.get("arrays", []):
                self.decode(snapshot)
            result = self.invoke(request)
            response = {
                "value": self.encode(result),
                "arrays": [
                    self.encode(self.arrays[token]) for token in self.dirty_arrays
                ],
            }
            self.published_arrays.update(self.dirty_arrays)
            self.dirty_arrays.clear()
        except JavaError as exc:
            response = {
                "error": {
                    "name": exc.name.rsplit(".", 1)[-1],
                    "className": exc.name,
                    "message": str(exc),
                }
            }
        except (ValueError, TypeError, LookupError, OverflowError) as exc:
            response = {
                "error": {
                    "name": "IllegalArgumentException",
                    "className": "java.lang.IllegalArgumentException",
                    "message": str(exc),
                }
            }
        except Exception as exc:  # Host exceptions must be catchable by source JS.
            response = {
                "error": {
                    "name": "RuntimeException",
                    "className": "java.lang.RuntimeException",
                    "message": str(exc),
                }
            }
        return json.dumps(response, ensure_ascii=True, allow_nan=False)
