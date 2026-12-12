import asyncio
import sys

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message
from spade.template import Template

from .asl import AslError, Interpreter, Lit, Parser, show


class BeliefNotInitiated(Exception):
    pass


class _Actions:
    """Where add_custom_actions() registers Python code for AgentSpeak."""

    def __init__(self):
        self.functions = {}

    def _register(self, kind, name, spec):
        if kind != "action" and not isinstance(spec, (tuple, list)):
            spec = (spec,)

        def decorator(function):
            self.functions[name] = (kind, function, spec)
            return function

        return decorator

    def add_function(self, name, types):
        return self._register("function", name, types)

    def add_predicate(self, name, types):
        return self._register("predicate", name, types)

    def add_procedure(self, name, types):
        return self._register("procedure", name, types)

    def add(self, name, arity=None):
        return self._register("action", name, arity)


def _literal(name, args):
    return Lit(name, [a for a in args])


class BDIBehaviour(CyclicBehaviour):
    def _engine(self):
        engine = self.agent.bdi_agent
        if engine is None:
            raise AslError(f"{self.agent.jid} has no AgentSpeak program loaded")
        return engine

    def set_belief(self, name, *args):
        """Add the belief, replacing any other belief with the same name."""
        engine = self._engine()
        new = _literal(name, args)
        same = [b for b in engine.beliefs if b.functor == name and len(b.args) == len(args)]
        for belief in same:
            if repr(belief) != repr(new):
                engine.remove_belief(belief)
        engine.add_belief(new)

    def remove_belief(self, name, *args):
        self._engine().remove_belief(_literal(name, args))

    def get_belief(self, key, source=False):
        for belief in self._engine().beliefs:
            if belief.functor == str(key):
                return repr(belief).replace('"', "")
        return None

    def get_belief_value(self, key):
        belief = self.get_belief(key)
        if belief and "(" in belief:
            return tuple(part.strip() for part in belief.split("(")[1].split(")")[0].split(","))
        return None

    def get_beliefs(self, source=False):
        return [repr(b).replace('"', "") for b in self._engine().beliefs]

    def print_beliefs(self, source=False):
        for belief in self.get_beliefs():
            print(belief)

    async def run(self):
        engine = self.agent.bdi_agent
        if engine is None or not self.agent.bdi_enabled:
            await asyncio.sleep(0.05)
            return
        msg = await self.receive(timeout=0.01)
        if msg:
            try:
                content = Parser(msg.body).literal()
                if msg.get_metadata("ilf_type") == "achieve":
                    engine.events.append(("+", "goal", content))
                elif msg.get_metadata("ilf_type") == "tell":
                    engine.add_belief(content)
            except AslError as exc:
                print(f"{self.agent.jid} could not read a BDI message: {exc}", file=sys.stderr)
        engine.step()
        while engine.outbox:
            to, kind, content = engine.outbox.pop(0)
            out = Message(to=to)
            out.set_metadata("performative", "BDI")
            out.set_metadata("ilf_type", kind)
            out.body = content
            await self.send(out)


class BDIAgent(Agent):
    """An agent whose behaviour is an AgentSpeak program."""

    def __init__(self, jid, password, asl, actions=None, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.asl_file = asl
        self.bdi_enabled = False
        self.bdi_agent = None
        self.bdi = BDIBehaviour()
        self.add_behaviour(self.bdi, Template(metadata={"performative": "BDI"}))
        self.bdi_actions = actions or _Actions()
        self.add_custom_actions(self.bdi_actions)
        self._load_asl()

    def add_custom_actions(self, actions):
        pass

    def pause_bdi(self):
        self.bdi_enabled = False

    def resume_bdi(self):
        self.bdi_enabled = True

    def set_asl(self, asl_file):
        self.asl_file = asl_file
        self._load_asl()

    def _load_asl(self):
        self.pause_bdi()
        try:
            with open(self.asl_file) as source:
                program = source.read()
        except FileNotFoundError:
            print(f"Warning: ASL specified for {self.jid} does not exist. Disabling BDI.", file=sys.stderr)
            self.asl_file = None
            return
        self.bdi_agent = Interpreter(program, str(self.jid), self.bdi_actions.functions)
        self.resume_bdi()
