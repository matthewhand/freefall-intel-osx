import asyncio

import pytest

from freefall.brain.calculator import calculator_stream
from freefall.providers import ProviderError


class Planner:
    def __init__(self, *answers):
        self.answers = iter(answers)

    async def stream(self, messages, *, max_tokens):
        assert "13 minus 2" in messages[0].content
        yield next(self.answers)


def collect(*answers):
    async def run():
        stream = calculator_stream(Planner(*answers), "Open Calculator and calculate 13 minus 2.", 512)
        return "".join([part async for part in stream])

    return asyncio.run(run())


PLAN = 'open "Calculator"\npress escape\npress 1\npress 3\npress minus\npress 2\npress equal\ndone "Entered the calculation"'


def test_retry_before_any_action():
    assert collect(PLAN[:-26], PLAN) == PLAN + "\n"


@pytest.mark.parametrize("bad", ["open \"Mail\"", "press return", "press 3", "press 2\npress 2"])
def test_wrong_commands_fail_closed(bad):
    with pytest.raises(ProviderError):
        collect(PLAN.replace("press 2", bad), "")


@pytest.mark.parametrize("task", ["Open Calculator", "Open Calculator and add 1+2 then email it", "Read 3+4 on screen"])
def test_other_tasks_use_regular_planner(task):
    assert calculator_stream(None, task, 512) is None
