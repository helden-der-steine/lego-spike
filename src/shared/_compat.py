"""
MicroPython compatibility shims for stdlib `dataclasses` and `enum`.

On the host PC (CPython 3.12+), imports the real stdlib `dataclass`, `IntEnum`,
and `StrEnum`. On Pybricks MicroPython (which omits `dataclasses` and `enum`),
provides lightweight fallbacks so shared models and enums work identically.
"""

def _fallback_dataclass(cls=None, **_kwargs):
    """Lightweight dataclass decorator compatible with Pybricks MicroPython.

    Pybricks compiles MicroPython with MICROPY_CPYTHON_COMPAT=0 (no `.__dict__`
    or `.__name__` on types) and MICROPY_PY_BUILTINS_PROPERTY=0 (no `property`).
    Every field on a shared dataclass must define a default value so `dir(c)`
    can discover it after MicroPython strips bare type annotations.
    """

    def wrap(c):
        defaults = {}
        for k in dir(c):
            if k.startswith("__"):
                continue
            v = getattr(c, k)
            if not callable(v) and not isinstance(v, (staticmethod, classmethod)):
                defaults[k] = v

        def __init__(self, **kwargs):
            for k, default in defaults.items():
                setattr(self, k, kwargs[k] if k in kwargs else default)

        def __repr__(self):
            cls_name = getattr(c, "__name__", str(c))
            fields = ", ".join(f"{k}={repr(getattr(self, k))}" for k in defaults)
            return f"{cls_name}({fields})"

        def __eq__(self, other):
            if not isinstance(other, c):
                return False
            return all(getattr(self, k) == getattr(other, k) for k in defaults)

        c.__init__ = __init__
        c.__repr__ = __repr__
        c.__eq__ = __eq__
        return c

    return wrap if cls is None else wrap(cls)


TYPE_CHECKING = False
if TYPE_CHECKING:
    from dataclasses import dataclass
    from enum import IntEnum, StrEnum
else:
    try:
        from enum import IntEnum, StrEnum
    except ImportError:
        IntEnum = object
        StrEnum = object

    try:
        from dataclasses import dataclass
    except ImportError:
        dataclass = _fallback_dataclass
