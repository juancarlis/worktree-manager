"""Interactive selection with an output record that cannot be mistaken for a path."""

import os
import subprocess
from dataclasses import dataclass


class SelectionError(RuntimeError):
    """The selector could not produce one trusted offered record."""


@dataclass(frozen=True, slots=True)
class Choice[Value]:
    display: str
    value: Value


def _escape_display(value: str) -> bytes:
    escaped = []
    for character in value:
        codepoint = ord(character)
        if character == "\\":
            escaped.append("\\\\")
        elif character.isprintable():
            escaped.append(character)
        elif codepoint <= 0xFF:
            escaped.append(f"\\x{codepoint:02x}")
        elif codepoint <= 0xFFFF:
            escaped.append(f"\\u{codepoint:04x}")
        else:
            escaped.append(f"\\U{codepoint:08x}")
    return os.fsencode("".join(escaped))


def choose[Value](
    choices: tuple[Choice[Value], ...], *, command: str = "cd"
) -> Value | None:
    """Return the value of the one exact record selected by fzf."""
    records: dict[bytes, Value] = {}
    for index, choice in enumerate(choices):
        identifier = f"wt-{index:08x}".encode("ascii")
        record = identifier + b"\t" + _escape_display(choice.display)
        records[record] = choice.value

    environment = os.environ.copy()
    environment.pop("FZF_DEFAULT_OPTS", None)
    environment.pop("FZF_DEFAULT_OPTS_FILE", None)
    try:
        result = subprocess.run(
            [
                "fzf",
                "--read0",
                "--print0",
                "--no-multi",
                "--delimiter=\t",
                "--with-nth=2..",
                f"--prompt=wt {command}> ",
            ],
            input=b"\0".join(records) + b"\0",
            # fzf draws its interactive interface on stderr. Capture only its result.
            stdout=subprocess.PIPE,
            check=False,
            env=environment,
        )
    except FileNotFoundError as exc:
        raise SelectionError(f"fzf is required for 'wt {command}'.") from exc
    except OSError as exc:
        raise SelectionError(f"Cannot run fzf: {exc.strerror}.") from exc

    if result.returncode in {1, 130}:
        return None
    if result.returncode:
        raise SelectionError(f"fzf exited with status {result.returncode}.")

    fields = result.stdout.split(b"\0")
    if len(fields) != 2 or not fields[0] or fields[1]:
        raise SelectionError("fzf returned an invalid selection.")
    try:
        return records[fields[0]]
    except KeyError as exc:
        raise SelectionError("fzf returned an invalid selection.") from exc
