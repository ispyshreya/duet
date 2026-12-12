"""Scripted providers for worker subprocesses (selected with --provider-factory when DUET_WEB_TESTING=1).
Behaviour comes from the environment: DUET_FAKE_DELAY (seconds per call), DUET_FAKE_CHILD_PIDFILE (each call
also starts a long-sleeping child process and appends its pid to that file)."""
import os
import subprocess
import sys
import time

from duet.schemas import Critique, Proposal
from fakes import FakeProvider, critique, proposal, review


def build(config):
    first, second = list(config.agents)
    delay = float(os.environ.get("DUET_FAKE_DELAY", "0"))
    pidfile = os.environ.get("DUET_FAKE_CHILD_PIDFILE")

    def on_call(_provider):
        if pidfile:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with open(pidfile, "a", encoding="utf-8") as file:
                file.write(f"{child.pid}\n")
        if delay:
            time.sleep(delay)

    class ByTheQuestion(FakeProvider):
        """Answers by the kind of question, not from a fixed script, so a resumed worker (a new process)
        behaves like the first one."""

        def __init__(self, name, other, text):
            super().__init__(name, on_call=on_call)
            self.other, self.text = other, text

        def run(self, prompt, schema, cwd, timeout):
            if schema is Proposal:
                self.script = [proposal(self.text)]
            elif schema is Critique:
                self.script = [critique(review(f"{self.other}-1"))]
            return super().run(prompt, schema, cwd, timeout)

    return {first: ByTheQuestion(first, second, "Use a queue"), second: ByTheQuestion(second, first, "Write tests")}
