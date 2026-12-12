"""The few names of python-agentspeak that custom actions of SPADE-BDI use."""
from spade_bdi.asl import AslError, Lit as Literal, Var, resolve, show
from spade_bdi.asl import unify as _unify


def asl_str(term):
    """The text of a term, as AgentSpeak writes it: kitchen, "hello", 3."""
    return show(term)


def grounded(term, scope):
    """The value of a term once its variables are replaced."""
    value = resolve(term, scope)
    if isinstance(value, Var):
        raise AslError(f"The variable {value.name} has no value yet")
    return value


def unify(term, value, scope, stack=None):
    """Bind the variables of term so that it equals value. True if it could."""
    env = _unify(term, value, scope)
    if env is None:
        return False
    scope.update(env)
    return True
