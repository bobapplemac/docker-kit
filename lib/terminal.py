# File:        lib/terminal.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Small, non-full-screen setup questions and numbered menus.
# SPDX-License-Identifier: 0BSD
"""Only imported on the interactive setup path. No persistent history or clipboard."""
import os
import sys
import textwrap

from prompt_toolkit import Application
from prompt_toolkit.application import get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.processors import BeforeInput, PasswordProcessor
from prompt_toolkit.output import ColorDepth, create_output

import lint


class Finished(Exception):
    pass


def keymap():
    keys = KeyBindings()

    @keys.add("c-c", eager=True)
    @keys.add("c-d", eager=True)
    def stop(event):
        event.app.exit(exception=KeyboardInterrupt())

    @keys.add("c-z", eager=True)
    def ignore(event):
        pass

    return keys


def run(windows, keys, focus=None):
    output = create_output(stdout=sys.stdout)
    if hasattr(output, "enable_cpr"):
        output.enable_cpr = False
    plain = "NO_COLOR" in os.environ or os.environ.get("TERM", "dumb") in ("", "dumb")
    app = Application(layout=Layout(HSplit(windows), focused_element=focus),
                      output=output, key_bindings=keys, full_screen=False, erase_when_done=True,
                      color_depth=ColorDepth.DEPTH_1_BIT if plain else ColorDepth.DEPTH_4_BIT)
    app.ttimeoutlen = 0.15
    return app.run()


def text(render):
    return Window(FormattedTextControl(render), dont_extend_height=True, wrap_lines=True, always_hide_cursor=True)


def width():
    return max(20, get_app().output.get_size().columns-2)


def wrapped(value, indent="  "):
    return textwrap.fill(lint.safe(value), width=width(), initial_indent=indent, subsequent_indent=indent,
                         break_long_words=False, break_on_hyphens=False)


def shortcuts(options):
    result = []
    used = 0
    for key, title in options:
        length = len(key) + len(title) + 5
        if used and used+length > width():
            result.append(("", "\n"))
            used = 0
        result.extend([("ansicyan", "  ["+key+"]"), ("", " "+title)])
        used += length
    return result


def menu(title, options, default=0, cancel=None):
    """Options are (stable action, visible label). Esc never means approval."""
    keys = keymap()
    index = default

    @keys.add("up")
    @keys.add("s-tab")
    @keys.add("down")
    @keys.add("tab")
    def move(event):
        nonlocal index
        step = -1 if event.key_sequence[0].key in (Keys.Up, Keys.BackTab) else 1
        index = (index+step) % len(options)

    @keys.add("enter")
    def select(event):
        event.app.exit(result=options[index][0])

    @keys.add("escape")
    def dismiss(event):
        event.app.exit(result=cancel)

    def number(event):
        event.app.exit(result=options[int(event.data)-1][0])

    for i in range(min(9, len(options))):
        keys.add(str(i+1))(number)

    def body():
        lines = [("bold", wrapped(title)+"\n\n")]
        for i, (_, label) in enumerate(options):
            prefix = "  " + (">" if i == index else " ") + f" [{i+1}] "
            lines.append(("bold ansicyan" if i == index else "", prefix + wrapped(label, " "*len(prefix)).lstrip() + "\n"))
        lines.append(("", "\n"))
        return lines + shortcuts([("↑↓","Navigate"), ("Enter","Select"), ("Esc","Exit" if cancel == "exit" else "Back")])

    return run([text(body)], keys)


def confirm(title):
    return menu(title, [(True, "Yes"), (False, "No")], default=1, cancel=False)


def question(name, progress, labels, description, suggestion, *, secret=False, require_value=False, selection=False):
    keys = keymap()
    buffer = Buffer(multiline=False)
    error = ""

    @keys.add("enter")
    def accept(event):
        nonlocal error
        if not buffer.text and require_value and not suggestion:
            error = "Supply a value or press Tab to defer."
        else:
            event.app.exit(result=("accept", buffer.text))

    @keys.add("s-tab")
    def previous(event):
        if not selection:
            event.app.exit(result=("previous", ""))

    @keys.add("tab")
    def skip(event):
        if not selection:
            event.app.exit(result=("deferred", ""))

    @keys.add("escape")
    def options(event):
        event.app.exit(result=("options", ""))

    @keys.add(Keys.BracketedPaste)
    def paste(event):
        nonlocal error
        value = event.data.rstrip("\r\n")
        if not value.isprintable():
            error = "Paste one printable line or edit .env manually."
            return
        buffer.insert_text(value)

    def heading():
        gap = width()-len(name)-len(progress)-2
        title = [("bold", "\n  " + name), ("", (" "*gap if gap > 1 else "\n  ") + progress + "\n")]
        for i, (style, label) in enumerate(labels):
            title.append((style, ("  " if not i else " · ") + label))
        if description:
            title.append(("", "\n\n" + wrapped(description)))
        title.append(("", "\n\n" if labels or description else "\n"))
        return title

    def prompt():
        return [("", "  Value"), ("ansigreen", " ["+lint.safe(suggestion)+"]" if suggestion else ""), ("", ": ")]

    def footer():
        keys = [("Enter", "Select"), ("Esc", "Back")] if selection else [
            ("Enter","Accept"), ("Tab","Next"), ("Shift+Tab","Previous"), ("Esc","Options")]
        return [("ansiyellow", "\n  " + error + "\n" if error else "\n\n")] + shortcuts(keys)

    processors = [PasswordProcessor(char="*")] if secret else []
    processors.append(BeforeInput(prompt))
    field = Window(BufferControl(buffer, input_processors=processors), dont_extend_height=True, wrap_lines=True)
    return run([text(heading), field, text(footer)], keys, field)


def choose(names):
    for index, name in enumerate(names, 1):
        print(f"    [{index}] {name}")
    while True:
        action, text_value = question("Reconfigure", "", [], "Choose numbers or ranges, such as 1,3-5.", "All", selection=True)
        if action != "accept":
            return None
        if not text_value.strip():
            return list(names)
        try:
            selected = set()
            for entry in text_value.split(","):
                first, dash, last = entry.partition("-")
                start, end = int(first), int(last) if dash else int(first)
                if not 1 <= start <= end <= len(names):
                    raise ValueError
                selected.update(range(start-1, end))
            return [names[i] for i in sorted(selected)]
        except ValueError:
            print("  Choose listed numbers or ascending ranges.")
