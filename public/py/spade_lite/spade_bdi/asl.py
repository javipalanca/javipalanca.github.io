"""A small AgentSpeak interpreter: beliefs, goals, plans, contexts.

Supported: initial beliefs and goals; plans triggered by +!goal, +belief and
-belief; contexts with &, not and comparisons; bodies with .print, +b, -b,
!goal, ?test, X = expression, .send and custom functions, predicates,
procedures and actions (also in a context).
Not supported: rules, annotations, plan failure handling (-!goal), and
returning values from a subgoal through an unbound variable.
"""

import re
import sys

_TOKEN = re.compile(
    r"""\s*(?:
        (?P<comment>//[^\n]*|/\*.*?\*/)
      | (?P<number>\d+\.\d+|\d+)
      | (?P<string>"(?:[^"\\]|\\.)*")
      | (?P<action>\.[a-z_]\w*)
      | (?P<name>[A-Za-z_]\w*)
      | (?P<op><-|>=|<=|==|\\==|[:;,()&+\-!?.><=*/])
    )""",
    re.VERBOSE | re.DOTALL,
)


class AslError(Exception):
    pass


class ActionFailed(AslError):
    """A custom action, or a predicate, did not succeed."""


class _Intention:
    def __init__(self, scope):
        self.scope = scope
        self.stack = []


class Var:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


class Lit:
    def __init__(self, functor, args=()):
        self.functor = functor
        self.args = tuple(args)

    def __repr__(self):
        return show(self, quote=True)


class Op:
    def __init__(self, op, left, right):
        self.op, self.left, self.right = op, left, right


def show(term, quote=False):
    if isinstance(term, str):
        return f'"{term}"' if quote else term
    if isinstance(term, float) and term.is_integer():
        return str(int(term))
    if isinstance(term, Lit):
        if not term.args:
            return term.functor
        return f"{term.functor}({', '.join(show(a, True) for a in term.args)})"
    return str(term)


def tokenize(source):
    tokens, pos = [], 0
    while pos < len(source):
        match = _TOKEN.match(source, pos)
        if not match:
            if source[pos:].strip() == "":
                break
            line = source.count("\n", 0, pos) + 1
            raise AslError(f"AgentSpeak syntax error on line {line}: unexpected {source[pos:].strip()[:12]!r}")
        pos = match.end()
        kind = match.lastgroup
        if kind != "comment":
            tokens.append((kind, match.group(kind), source.count("\n", 0, match.start(kind)) + 1))
    return tokens


class Parser:
    def __init__(self, source):
        self.tokens = tokenize(source)
        self.i = 0

    def peek(self):
        return self.tokens[self.i][1] if self.i < len(self.tokens) else None

    def kind(self):
        return self.tokens[self.i][0] if self.i < len(self.tokens) else None

    def next(self):
        token = self.tokens[self.i]
        self.i += 1
        return token[1]

    def error(self, expected):
        if self.i < len(self.tokens):
            _, value, line = self.tokens[self.i]
            raise AslError(f"AgentSpeak syntax error on line {line}: expected {expected}, found {value!r}")
        raise AslError(f"AgentSpeak syntax error: expected {expected}, but the program ends")

    def expect(self, value):
        if self.peek() != value:
            self.error(repr(value))
        self.next()

    def program(self):
        beliefs, goals, plans = [], [], []
        while self.i < len(self.tokens):
            if self.peek() == "!":
                self.next()
                goals.append(self.literal())
            elif self.peek() in ("+", "-"):
                plans.append(self.plan())
            else:
                beliefs.append(self.literal())
            self.expect(".")
        return beliefs, goals, plans

    def plan(self):
        sign = self.next()
        kind = "belief"
        if self.peek() in ("!", "?"):
            kind = "goal" if self.next() == "!" else "test"
        head = self.literal()
        context, body = [], []
        if self.peek() == ":":
            self.next()
            context.append(self.condition())
            while self.peek() == "&":
                self.next()
                context.append(self.condition())
        if self.peek() == "<-":
            self.next()
            body.append(self.step())
            while self.peek() == ";":
                self.next()
                body.append(self.step())
        return (sign, kind, head, context, body)

    def condition(self):
        if self.kind() == "action":
            name = self.next()
            return ("action", name, self.arguments())
        if self.peek() == "not":
            self.next()
            return ("not", self.condition())
        if self.peek() == "true":
            self.next()
            return ("true",)
        left = self.expr()
        if self.peek() in (">", "<", ">=", "<=", "==", "\\==", "="):
            return ("cmp", self.next(), left, self.expr())
        if not isinstance(left, Lit):
            self.error("a belief or a comparison")
        return ("query", left)

    def step(self):
        token = self.peek()
        if token in ("!", "?", "+", "-"):
            self.next()
            return ({"!": "goal", "?": "test", "+": "add", "-": "del"}[token], self.literal())
        if self.kind() == "action":
            name = self.next()
            return ("action", name, self.arguments())
        left = self.expr()
        if self.peek() in (">", "<", ">=", "<=", "==", "\\==", "="):
            return ("cmp", self.next(), left, self.expr())
        self.error("an action, a goal (!g), a belief change (+b, -b) or a comparison")

    def arguments(self):
        args = []
        if self.peek() == "(":
            self.next()
            if self.peek() != ")":
                args.append(self.expr())
                while self.peek() == ",":
                    self.next()
                    args.append(self.expr())
            self.expect(")")
        return args

    def literal(self):
        if self.kind() != "name" or self.peek()[0].isupper() or self.peek()[0] == "_":
            self.error("a name starting with a lowercase letter")
        return Lit(self.next(), self.arguments())

    def expr(self):
        left = self.term()
        while self.peek() in ("+", "-"):
            left = Op(self.next(), left, self.term())
        return left

    def term(self):
        left = self.factor()
        while self.peek() in ("*", "/"):
            left = Op(self.next(), left, self.factor())
        return left

    def factor(self):
        kind, value = self.kind(), self.peek()
        if kind == "number":
            self.next()
            return float(value) if "." in value else int(value)
        if kind == "string":
            self.next()
            return value[1:-1].replace('\\"', '"')
        if value == "(":
            self.next()
            inner = self.expr()
            self.expect(")")
            return inner
        if value == "-":
            self.next()
            return Op("-", 0, self.factor())
        if kind == "name":
            if value[0].isupper() or value[0] == "_":
                self.next()
                return Var(value)
            return self.literal()
        self.error("a value")


def resolve(term, env):
    """Replace bound variables and work out arithmetic."""
    if isinstance(term, Var):
        return resolve(env[term.name], env) if term.name in env else term
    if isinstance(term, Lit):
        return Lit(term.functor, [resolve(a, env) for a in term.args])
    if isinstance(term, Op):
        left, right = resolve(term.left, env), resolve(term.right, env)
        for side in (left, right):
            if isinstance(side, Var):
                raise AslError(f"The variable {side.name} has no value yet")
        if term.op == "+" and (isinstance(left, str) or isinstance(right, str)):
            return show(left) + show(right)
        try:
            return {"+": lambda: left + right, "-": lambda: left - right,
                    "*": lambda: left * right, "/": lambda: left / right}[term.op]()
        except TypeError:
            raise AslError(f"Cannot compute {show(left)} {term.op} {show(right)}")
    return term


def unify(a, b, env):
    """Extend env so that a and b become equal, or return None."""
    a, b = resolve(a, env), resolve(b, env)
    if isinstance(a, Var):
        return {**env, a.name: b}
    if isinstance(b, Var):
        return {**env, b.name: a}
    if isinstance(a, Lit) and isinstance(b, Lit):
        if a.functor != b.functor or len(a.args) != len(b.args):
            return None
        for x, y in zip(a.args, b.args):
            env = unify(x, y, env)
            if env is None:
                return None
        return env
    if isinstance(a, Lit) or isinstance(b, Lit):
        return None
    return env if a == b and isinstance(a, str) == isinstance(b, str) else None


def _convert(spec, value):
    """A value for Python, as python-agentspeak converts it with a spec."""
    if isinstance(value, Var):
        raise AslError(f"The variable {value.name} has no value yet")
    if spec is None:
        return value
    if spec is int:
        return int(value)
    if spec is float:
        return float(value)
    if spec is tuple:
        return tuple(value)
    if getattr(spec, "__name__", "") == "asl_str":
        return show(value)
    if not isinstance(value, spec):
        raise AslError(f"spec {spec!r} does not match {type(value)!r}")
    return value


class Interpreter:
    def __init__(self, source, name, functions=None):
        self.name = name
        self.functions = functions or {}
        self.beliefs = []
        self.events = []
        self.outbox = []
        self._fresh = 0
        beliefs, goals, self.plans = Parser(source).program()
        for belief in beliefs:
            self.add_belief(belief)
        for goal in goals:
            self.events.append(("+", "goal", goal))

    # ---- beliefs ---------------------------------------------------
    def add_belief(self, belief):
        if not any(unify(belief, known, {}) == {} for known in self.beliefs):
            self.beliefs.append(belief)
            self.events.append(("+", "belief", belief))

    def remove_belief(self, pattern):
        for known in list(self.beliefs):
            if unify(pattern, known, {}) is not None:
                self.beliefs.remove(known)
                self.events.append(("-", "belief", known))

    # ---- reasoning -------------------------------------------------
    def step(self):
        """Handle every pending event. Returns True if something happened."""
        worked = False
        while self.events:
            sign, kind, term = self.events.pop(0)
            worked = True
            try:
                self.handle(sign, kind, term, required=(kind == "goal"))
            except AslError as exc:
                print(f"{self.name} {exc}", file=sys.stderr)
        return worked

    def handle(self, sign, kind, term, required):
        for plan_sign, plan_kind, head, context, body in self.plans:
            if (plan_sign, plan_kind) != (sign, kind):
                continue
            env = unify(self.rename(head), term, {})
            if env is None:
                continue
            for solution in self.solve(context, env):
                self.run(body, solution)
                return
        if required:
            raise AslError(f"No applicable plan for {sign}!{show(term, True)}")

    def rename(self, head):
        return head  # plan variables live in the plan's own environment

    def solve(self, conditions, env):
        if not conditions:
            yield env
            return
        first, rest = conditions[0], conditions[1:]
        if first[0] == "true":
            yield from self.solve(rest, env)
        elif first[0] == "not":
            if not any(True for _ in self.solve([first[1]], env)):
                yield from self.solve(rest, env)
        elif first[0] == "query":
            for known in list(self.beliefs):
                found = unify(first[1], known, env)
                if found is not None:
                    yield from self.solve(rest, found)
        elif first[0] == "action":
            try:
                found = self.action(first[1], first[2], env)
            except ActionFailed:
                return
            yield from self.solve(rest, found)
        else:
            found = self.compare(first[1], first[2], first[3], env)
            if found is not None:
                yield from self.solve(rest, found)

    def compare(self, op, left, right, env):
        if op == "=":
            return unify(left, right, env)
        a, b = resolve(left, env), resolve(right, env)
        for side in (a, b):
            if isinstance(side, Var):
                raise AslError(f"The variable {side.name} has no value yet")
        if op == "==":
            ok = unify(a, b, {}) is not None
        elif op == "\\==":
            ok = unify(a, b, {}) is None
        else:
            try:
                ok = {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]
            except TypeError:
                raise AslError(f"Cannot compare {show(a)} and {show(b)}")
        return env if ok else None

    def run(self, body, env):
        for step in body:
            kind = step[0]
            if kind == "action":
                env = self.action(step[1], step[2], env)
            elif kind == "cmp":
                env = self.compare(step[1], step[2], step[3], env)
                if env is None:
                    raise AslError("A plan failed: a comparison in its body is false")
            elif kind == "add":
                self.add_belief(self.ground(step[1], env))
            elif kind == "del":
                self.remove_belief(resolve(step[1], env))
            elif kind == "test":
                found = next(self.solve([("query", step[1])], env), None)
                if found is None:
                    raise AslError(f"Test goal failed: ?{show(step[1], True)}")
                env = found
            elif kind == "goal":
                self.handle("+", "goal", self.detach(resolve(step[1], env)), required=True)

    def ground(self, term, env):
        term = resolve(term, env)
        for arg in term.args:
            if isinstance(arg, Var):
                raise AslError(f"The variable {arg.name} has no value yet")
        return term

    def detach(self, term):
        """Unbound variables of the caller must not clash with the callee's."""
        if isinstance(term, Var):
            self._fresh += 1
            return Var(f"_G{self._fresh}")
        if isinstance(term, Lit):
            return Lit(term.functor, [self.detach(a) for a in term.args])
        return term

    def action(self, name, args, env):
        if name == ".print":
            text = " ".join(show(resolve(a, env)) for a in args)
            print(f"{self.name} {text}")
            return env
        if name == ".send":
            if len(args) != 3:
                raise AslError(".send needs three arguments: receiver, tell or achieve, content")
            to, kind, content = (resolve(a, env) for a in args)
            self.outbox.append((show(to), show(kind), show(content, True)))
            return env
        if name in self.functions:
            kind, function, spec = self.functions[name]
            if kind == "action":
                if spec is not None and len(args) != spec:
                    raise AslError(f"Unknown action {name}/{len(args)}")
                intention = _Intention(dict(env))
                for _ in function(None, Lit(name, args), intention) or ():
                    return intention.scope          # it yielded: it succeeded
                raise ActionFailed(f"plan failure: {name}{show(Lit('', args))}")
            values = [_convert(t, resolve(a, env)) for t, a in zip(spec, args)]
            result = function(*values)
            if kind == "predicate" and not result:
                raise ActionFailed(f"plan failure: {name} is false")
            if kind == "function" and len(args) > len(spec):
                env = unify(args[len(spec)], result, env)
                if env is None:
                    raise ActionFailed(f"{name} returned {result!r}, which does not match")
            return env
        raise AslError(f"Unknown action {name}")
