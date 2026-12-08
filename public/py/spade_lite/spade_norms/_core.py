import sys
from enum import Enum


class NormType(Enum):
    PROHIBITION = 0
    PERMISSION = 1
    OBLIGATION = 2


class NormativeActionStatus(Enum):
    NOT_REGULATED = 0
    ALLOWED = 1
    FORBIDDEN = 2
    INVIOLABLE = 100


class NormIssuer(Enum):
    SELF = 0
    SOCIETY = 1
    ORGANIZATION = 2


class Norm:
    """A rule about an action: a name, a type and a condition function."""

    def __init__(self, name, norm_type, condition_fn, activation_fn=None, is_active=True,
                 reward_cb=None, penalty_cb=None, roles=None, domain=0, inviolable=True,
                 issuer=NormIssuer.ORGANIZATION):
        if not isinstance(norm_type, NormType):
            raise TypeError("norm_type must be a NormType, e.g. NormType.PROHIBITION")
        if not callable(condition_fn):
            raise TypeError("condition_fn must be a function that takes the agent")
        self.name = name
        self.norm_type = norm_type
        self.condition_fn = condition_fn
        self.reward_cb = reward_cb
        self.penalty_cb = penalty_cb
        self.roles = roles or []
        self.domain = domain
        self.inviolable = inviolable
        self.issuer = issuer

    def __eq__(self, other):
        return isinstance(other, Norm) and self.name == other.name and self.norm_type == other.norm_type

    __hash__ = object.__hash__


class NormativeAction:
    """Something an agent does that norms can regulate."""

    def __init__(self, name, action_fn, domain=0):
        self.name = name
        self.action_fn = action_fn
        self.domain = domain


class NormativeResponse:
    def __init__(self, action, responseType=NormativeActionStatus.NOT_REGULATED,
                 norms_allowing=None, norms_forbidding=None):
        self.action = action
        self.response_type = responseType
        self.norms_allowing = norms_allowing if norms_allowing is not None else []
        self.norms_forbidding = norms_forbidding if norms_forbidding is not None else []

    def add_allowing_norm(self, norm):
        self.norms_allowing.append(norm)
        if self.response_type in (None, NormativeActionStatus.ALLOWED, NormativeActionStatus.NOT_REGULATED):
            self.response_type = NormativeActionStatus.ALLOWED

    def add_forbidding_norm(self, norm):
        self.norms_forbidding.append(norm)
        if norm.inviolable or self.response_type == NormativeActionStatus.INVIOLABLE:
            self.response_type = NormativeActionStatus.INVIOLABLE
        else:
            self.response_type = NormativeActionStatus.FORBIDDEN


class NormativeReasoningEngine:
    """Decides whether to act, given what the norms say. Override inference()."""

    def inference(self, agent, norm_response):
        return norm_response.response_type in (
            NormativeActionStatus.NOT_REGULATED,
            NormativeActionStatus.ALLOWED,
        )


class NormativeEngine:
    """The norms in force, organised by domain."""

    def __init__(self, norm=None, norm_list=None):
        self.norm_db = {}
        if norm_list is not None:
            self.add_norms(norm_list)
        if norm is not None:
            self.add_norm(norm)

    def add_norms(self, norms):
        for norm in norms:
            self.add_norm(norm)

    def add_norm(self, norm):
        if not isinstance(norm, Norm):
            raise TypeError("A NormativeEngine holds Norm objects")
        if not self.contains_norm(norm):
            self.norm_db.setdefault(norm.domain, []).append(norm)

    def contains_norm(self, in_norm):
        return in_norm in self.norm_db.get(in_norm.domain, [])

    def remove_norm(self, norm):
        if self.contains_norm(norm):
            self.norm_db[norm.domain].remove(norm)

    def get_norms(self):
        return [norm for norms in self.norm_db.values() for norm in norms]

    def get_appliable_norms(self, domain, agent):
        norms = list(self.norm_db.get(domain, []))
        for concern in agent.normative.concerns.get(domain, []):
            if concern not in norms:
                norms.append(concern)
        return [n for n in norms if not n.roles or agent.role in n.roles]

    def check_legislation(self, action, agent):
        response = NormativeResponse(action=action)
        for norm in self.get_appliable_norms(action.domain, agent):
            result = norm.condition_fn(agent)
            if not isinstance(result, NormativeActionStatus):
                raise TypeError(
                    f"The condition of norm '{norm.name}' must return a NormativeActionStatus"
                )
            if result in (NormativeActionStatus.FORBIDDEN, NormativeActionStatus.INVIOLABLE):
                response.add_forbidding_norm(norm)
            if result == NormativeActionStatus.ALLOWED:
                response.add_allowing_norm(norm)
        return response


class NormativeComponent:
    def __init__(self, agent, normative_engine, reasoning_engine, actions=None, concerns=None):
        self.agent = agent
        self.normative_engine = normative_engine
        self.reasoning_engine = reasoning_engine or NormativeReasoningEngine()
        self.concerns = concerns or {}
        self.actions = {}
        self.total_norms_broken = 0
        self.add_actions(actions or [])

    def set_normative_engine(self, normative_engine):
        self.normative_engine = normative_engine

    def add_action(self, action):
        self.actions[action.name] = action

    def add_actions(self, action_list):
        for action in action_list:
            self.add_action(action)

    async def perform(self, action_name, action_kw=None):
        """Do the action if the norms allow it. Returns (done, result, callbacks)."""
        if action_name not in self.actions:
            raise Exception(f"Action with name {action_name} does not exist in action dict")
        action = self.actions[action_name]
        response = None
        do_action = True
        if self.normative_engine is not None:
            response = self.normative_engine.check_legislation(action, self.agent)
            do_action = self.reasoning_engine.inference(self.agent, response)
        result = None
        if do_action:
            result = await action.action_fn(self.agent, **(action_kw or {}))
        callbacks = {}
        if response is not None and response.response_type in (
            NormativeActionStatus.FORBIDDEN,
            NormativeActionStatus.INVIOLABLE,
        ):
            for norm in response.norms_forbidding:
                if do_action:
                    self.total_norms_broken += 1
                    callback = norm.penalty_cb
                else:
                    callback = norm.reward_cb
                callbacks[norm.name] = await callback(self.agent) if callback else None
        return bool(do_action), result, callbacks


class NormativeMixin:
    """Gives an agent ``self.normative``. Put it before Agent in the class definition."""

    def __init__(self, *args, role=0, normative_engine=None, reasoning_engine=None,
                 actions=None, concerns=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.role = role
        self.normative = NormativeComponent(self, normative_engine, reasoning_engine, actions, concerns)
