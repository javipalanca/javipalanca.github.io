"""spade_norms-lite: normative agents for the Learn SPADE course.

Mirrors the spade_norms plugin, including its module paths
(spade_norms.norms.norm, spade_norms.engines.norm_engine, ...).
Not implemented: the web interface for norms and the trace store.
"""

import sys
import types

from . import _core
from ._core import *  # noqa: F401,F403
from ._core import (
    Norm, NormativeAction, NormativeActionStatus, NormativeComponent, NormativeEngine,
    NormativeMixin, NormativeReasoningEngine, NormativeResponse, NormIssuer, NormType,
)

__version__ = "lite"

_LAYOUT = {
    "norms": [],
    "norms.norm": ["Norm"],
    "norms.norm_enums": ["NormType", "NormativeActionStatus", "NormIssuer"],
    "norms.normative_response": ["NormativeResponse"],
    "actions": [],
    "actions.normative_action": ["NormativeAction"],
    "engines": [],
    "engines.norm_engine": ["NormativeEngine"],
    "engines.reasoning_engine": ["NormativeReasoningEngine"],
    "spade_norms": ["NormativeMixin", "NormativeComponent"],
}

for _path, _names in _LAYOUT.items():
    _module = types.ModuleType(f"{__name__}.{_path}")
    _module.__path__ = []
    for _name in _names or [n for names in _LAYOUT.values() for n in names]:
        setattr(_module, _name, getattr(_core, _name))
    sys.modules[_module.__name__] = _module
