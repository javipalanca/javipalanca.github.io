import asyncio
import itertools
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta

from . import _runtime
from .container import Container
from .events import EventKind, behaviour_ref
from .message import Message


class BehaviourNotFinishedException(Exception):
    pass


class NotValidState(Exception):
    pass


class NotValidTransition(Exception):
    pass


_KILLED = object()  # result of a wait interrupted by kill()


def _resolve(waiter, result):
    if not waiter.done():
        waiter.set_result(result)


_behaviour_ids = itertools.count(1)


def _describe(value):
    """A value (e.g. an exit code) as it can be sent as JSON."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, BaseException):
        return f"{type(value).__name__}: {value}"
    return repr(value)


class CyclicBehaviour:
    """Runs run() again and again until it is killed."""

    def __init__(self):
        self.id = next(_behaviour_ids)
        self.agent = None
        self.template = None
        self.queue = None
        self._force_kill = False
        self._is_done = False
        self._exit_code = 0
        self._started = False
        self._task = None
        self._finished = asyncio.Event()
        self._waiters = set()  # waits that kill() interrupts
        self._message_waiters = set()  # waits that a new message ends

    def __str__(self):
        cls = type(self)
        return "{}/{}".format("/".join(b.__name__ for b in cls.__bases__), cls.__name__)

    def _publish(self, kind, **data):
        if self.agent is not None:
            self.agent.events.behaviour_event(kind, self, **data)

    # ---- wiring -----------------------------------------------------
    def set_agent(self, agent):
        self.agent = agent
        self.queue = asyncio.Queue()

    def set_template(self, template):
        self.template = template

    def match(self, message):
        return self.template.match(message) if self.template else True

    def set(self, name, value):
        self.agent.set(name, value)

    def get(self, name):
        return self.agent.get(name)

    # ---- lifecycle --------------------------------------------------
    def _start(self):
        self._started = True
        self._task = asyncio.ensure_future(self._main())
        _runtime.runtime.tasks.add(self._task)

    async def _main(self):
        name = type(self).__name__
        self._publish(EventKind.BEHAVIOUR_STARTED)
        try:
            await self.on_start()
            while not self._done() and not self._force_kill:
                await self._run()
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            # kill() while waiting in receive() (or for the next period), or the
            # agent cancelling it after the timeout of stop(): on_end still runs
            self._force_kill = True
            task = asyncio.current_task()
            if task is not None and hasattr(task, "uncancel"):
                task.uncancel()
        except Exception as exc:
            _runtime.report(exc, f"Exception running behaviour {name}:")
            self.kill(exit_code=exc)
        try:
            await self.on_end()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            _runtime.report(exc, f"Exception running on_end in behaviour {name}:")
            self.kill(exit_code=exc)
        self._is_done = True
        self._publish(
            EventKind.BEHAVIOUR_ENDED,
            killed=self._force_kill,
            exit_code=_describe(self._exit_code),
        )
        self._finished.set()

    async def _run(self):
        await self.run()

    def _done(self):
        return False

    async def on_start(self):
        """Runs once, before the first run()."""

    async def run(self):
        """The body of the behaviour. Override it."""
        raise NotImplementedError

    async def on_end(self):
        """Runs once, after the behaviour has finished or been killed."""

    def kill(self, exit_code=None):
        """Stop the behaviour. A wait in receive() (or for the next period) ends at once."""
        self._force_kill = True
        if exit_code is not None:
            self._exit_code = exit_code
        for waiter in list(self._waiters):
            _resolve(waiter, _KILLED)

    async def _wait(self, timeout, for_message=False):
        """Wait `timeout` seconds (None: no limit), or until a message arrives."""
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        timer = None
        if timeout is not None and timeout != math.inf:
            timer = loop.call_later(timeout, _resolve, waiter, False)
        self._waiters.add(waiter)
        if for_message:
            self._message_waiters.add(waiter)
        try:
            result = await waiter
        finally:
            self._waiters.discard(waiter)
            self._message_waiters.discard(waiter)
            if timer is not None:
                timer.cancel()
        if result is _KILLED:
            raise asyncio.CancelledError(f"Behaviour {type(self).__name__} killed")
        return result

    def is_killed(self):
        return self._force_kill

    def is_done(self):
        return self._is_done

    async def join(self, timeout=None):
        """Wait until the behaviour has finished. Raises TimeoutError after `timeout` seconds."""
        try:
            await asyncio.wait_for(self._finished.wait(), timeout)
        except asyncio.TimeoutError:
            raise TimeoutError from None

    @property
    def exit_code(self):
        if self._is_done or self._force_kill:
            return self._exit_code
        raise BehaviourNotFinishedException

    @exit_code.setter
    def exit_code(self, value):
        self._exit_code = value

    # ---- messaging --------------------------------------------------
    # ---- files (HTTP File Upload, XEP-0363) ---------------------------------
    async def upload_file(self, filename, input_file=None):
        """Upload a file to the server; returns its URL (None if it fails).

        Here the "server" keeps the file in memory, at a URL like the real one."""
        import os
        import uuid

        try:
            data = input_file.read() if input_file is not None else open(filename, "rb").read()
        except OSError as error:
            sys.stderr.write(f"Service unavailable: {error}\n")
            return None
        url = f"http://localhost:9090/upload/{uuid.uuid4().hex[:8]}/{os.path.basename(filename)}"
        _runtime.runtime.files[url] = bytes(data)
        await asyncio.sleep(0)
        return url

    async def send_file(self, to, url):
        """Send the URL of an uploaded file to `to` (performative "0363", metadata url)."""
        msg = Message(to=to)
        msg.set_metadata("performative", "0363")
        msg.set_metadata("url", url)
        await self.send(msg)

    async def upload_and_send_file(self, to, filename, input_file=None):
        url = await self.upload_file(filename, input_file)
        if url:
            await self.send_file(to, url)
        return url

    async def download_file(self, url, dest_path=None):
        """Download an uploaded file into the directory dest_path; returns its Path (None if it fails)."""
        import os
        from pathlib import Path

        path = Path(dest_path if dest_path is not None else os.getcwd())
        if path.suffix or not path.is_dir():
            raise ValueError("dest_path must be an existing valid dir, with no filename")
        data = _runtime.runtime.files.get(url)
        await asyncio.sleep(0)
        if data is None:
            sys.stderr.write(f"Error downloading from {url}: HTTP 404\n")
            return None
        target = path / (url.rstrip("/").rsplit("/", 1)[-1] or "download")
        target.write_bytes(data)
        return target

    @property
    def presence(self):
        """The presence manager of the agent (self.agent.presence)."""
        return self.agent.presence

    def barrier(self, name, participants=None, **kwargs):
        """A barrier of the agent of this behaviour (see Agent.barrier)."""
        return self.agent.barrier(name, participants, **kwargs)

    async def send(self, msg):
        if not isinstance(msg, Message):
            raise TypeError("send() expects a spade.message.Message")
        if msg.to is None:
            raise ValueError("The message has no receiver: set its 'to' field")
        if not msg.sender:
            msg.sender = str(self.agent.jid)
        Container()._hook_send(msg, self)
        await asyncio.sleep(0)
        _runtime.deliver(msg)
        self.agent.events.publish(EventKind.MESSAGE_SENT, message=msg, behaviour=behaviour_ref(self))

    async def receive(self, timeout=None):
        """The next message for this behaviour.

        receive() or receive(timeout=0): does not wait (None if the mailbox is empty).
        receive(timeout=10): waits at most 10 seconds, then returns None.
        receive(timeout=math.inf): waits without a time limit.
        kill() interrupts the wait: the current run() ends there, and on_end() runs.
        """
        if self.queue.empty():
            if not timeout or timeout < 0 or self._force_kill:
                return None
            if not await self._wait(timeout, for_message=True):
                return None
            if self.queue.empty():
                return None
        msg = self.queue.get_nowait()
        Container()._hook_receive(msg, self)
        return msg

    def enqueue(self, message):
        self.queue.put_nowait(message)
        for waiter in list(self._message_waiters):
            _resolve(waiter, True)

    def mailbox_size(self):
        return self.queue.qsize()


Behaviour = CyclicBehaviour  # SPADE 4.2: the base class of every behaviour


class OneShotBehaviour(CyclicBehaviour):
    """Runs run() exactly once."""

    def __init__(self):
        super().__init__()
        self._already_executed = False

    async def _run(self):
        await self.run()
        self._already_executed = True

    def _done(self):
        return self._already_executed


class PeriodicBehaviour(CyclicBehaviour):
    """Runs run() every `period` seconds, optionally starting at `start_at`."""

    def __init__(self, period, start_at=None):
        super().__init__()
        self._period = None
        self.period = period
        self._next_activation = start_at or datetime.now()

    @property
    def period(self):
        return self._period

    @period.setter
    def period(self, value):
        if value < 0:
            raise ValueError("Period must be greater or equal than zero.")
        self._period = timedelta(seconds=value)

    async def _run(self):
        now = datetime.now()
        if now >= self._next_activation:
            self._next_activation += self._period
            await self.run()
        else:
            await self._wait((self._next_activation - now).total_seconds())  # kill() ends it


class TimeoutBehaviour(OneShotBehaviour):
    """Runs run() once, when the clock reaches `start_at`."""

    def __init__(self, start_at):
        super().__init__()
        self._timeout = start_at
        self._timeout_triggered = False

    async def _run(self):
        now = datetime.now()
        if now >= self._timeout:
            self._timeout_triggered = True
            await self.run()
        else:
            await self._wait((self._timeout - now).total_seconds())  # kill() ends it

    def _done(self):
        return self._timeout_triggered


class State(OneShotBehaviour):
    """One state of an FSMBehaviour."""

    def __init__(self):
        super().__init__()
        self.next_state = None

    def set_next_state(self, state_name):
        self.next_state = state_name


class FSMBehaviour(CyclicBehaviour):
    """A finite state machine whose states are behaviours."""

    def __init__(self):
        super().__init__()
        self._states = {}
        self._transitions = defaultdict(list)
        self.current_state = None
        self.setup()

    def setup(self):
        """Override to add states and transitions."""

    def add_state(self, name, state, initial=False):
        if not isinstance(state, State):
            raise AttributeError("state must be subclass of spade.behaviour.State")
        self._states[name] = state
        if initial:
            self.current_state = name

    def add_transition(self, source, dest):
        self._transitions[source].append(dest)

    def is_valid_transition(self, source, dest):
        if dest not in self._states or source not in self._states:
            raise NotValidState
        if dest not in self._transitions[source]:
            raise NotValidTransition
        return True

    def get_state(self, name):
        return self._states[name]

    async def _run(self):
        if self.current_state not in self._states:
            raise NotValidState("The FSM has no initial state")
        state = self._states[self.current_state]
        state.agent = self.agent
        state.receive = self.receive
        self._publish(EventKind.FSM_STATE, state=self.current_state)
        await state.on_start()
        await state.run()
        await state.on_end()
        dest = state.next_state
        # chosen in each run: a state that runs again without set_next_state() is final
        state.next_state = None
        if not dest:
            self.kill()  # a state that names no successor is final
            return
        try:
            self.is_valid_transition(self.current_state, dest)
        except (NotValidState, NotValidTransition) as exc:
            print(
                f"FSM: cannot go from {self.current_state!r} to {dest!r} "
                f"({type(exc).__name__})",
                file=sys.stderr,
            )
            self.kill(exit_code=exc)
            return
        self._publish(EventKind.FSM_TRANSITION, source=self.current_state, dest=dest)
        self.current_state = dest
