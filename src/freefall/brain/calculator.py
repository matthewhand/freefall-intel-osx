"""Short, text-only Glimmer plans for explicit macOS Calculator requests."""

import re

from ..providers import Message, ProviderError

_REQUEST = re.compile(
    r"(?:please )?(?:open|use|launch) (?:the )?(?:macos )?calculator(?: app)?"
    r"(?:,? (?:and |to |then )?(?:calculate |compute |add |enter )?|: )"
    r"([0-9]{1,8}) *([+*/-]|plus|minus|times|divided by) *([0-9]{1,8})[.?!]?",
    re.IGNORECASE,
)
_KEYS = {
    "+": "shift+equal",
    "plus": "shift+equal",
    "-": "minus",
    "minus": "minus",
    "*": "shift+8",
    "times": "shift+8",
    "/": "/",
    "divided by": "/",
}
_PROMPT = """Plan a macOS Calculator task. Output only plain Freefall command lines, no markdown or explanation.
First line: open "Calculator"
Second line: press escape
Enter the requested calculation using one press per line. Digits use press N, addition uses press shift+equal, subtraction press minus, multiplication press shift+8, division press /. Evaluate with press equal. Never type text or use Return.
Last line: done "Entered the calculation"
Task: """


def calculator_stream(provider, task, max_tokens):
    match = _REQUEST.fullmatch(" ".join(task.split()))
    if not match:
        return None
    left, op, right = match.groups()
    keys = [*left, _KEYS[op.lower()], *right]

    async def plan():
        # Buffer before dispatch. A retry cannot repeat partially executed keys.
        for _ in range(2):
            chunks = [part async for part in provider.stream([Message("user", _PROMPT + task)], max_tokens=max_tokens)]
            lines = [line.strip() for line in "".join(chunks).splitlines() if line.strip()]
            if (
                lines[:2] == ['open "Calculator"', "press escape"]
                and lines[2:-2] == ["press " + key for key in keys]
                and lines[-2:] == ["press equal", 'done "Entered the calculation"']
            ):
                yield "\n".join(lines) + "\n"
                return
        raise ProviderError("Calculator plan did not match the requested keys. No input was sent.")

    return plan()
