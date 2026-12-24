# File:        lib/terminal.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Non-full-screen questions, review screens and numbered menus.
# SPDX-License-Identifier: 0BSD
"""Only imported on interactive paths. No persistent history or clipboard."""
from contextlib import contextmanager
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


_banner = ""


@contextmanager
def screen(title):
    """Keep the active workflow visible while questions and reviews replace one another."""
    global _banner
    previous, _banner = _banner, title
    try:
        yield
    finally:
        _banner = previous


def banner():
    if not _banner:
        return []
    lines = []
    for line in _banner.splitlines():
        for part in textwrap.wrap(lint.safe(line), width=width(), break_on_hyphens=False,
                                  subsequent_indent="    ") or [""]:
            lines.append(("bold" if not lines else "", part+"\n"))
    return lines + [("", "\n")]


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


def heading(name, progress=""):
    name = lint.safe(name)
    gap = width()-len(name)-len(progress)-2
    return [("bold", "  " + name), ("", ((" "*gap if gap > 1 else "\n  ") + progress if progress else "") + "\n")]


def menu(title, options, default=0, cancel=None, *, review=None, verbose=False, progress="", actions=()):
    """Options are (stable action, visible label). Esc never means approval.

    A review may supply a function of the verbose flag. Never repeat IO on redraw.
    """
    keys = keymap()
    index = default
    offset = 0
    page_size = 1

    @keys.add("up")
    @keys.add("s-tab")
    @keys.add("down")
    @keys.add("tab")
    def move(event):
        nonlocal index
        step = -1 if event.key_sequence[0].key in (Keys.Up, Keys.BackTab) else 1
        index = (index+step) % len(options)

    @keys.add("pageup")
    @keys.add("pagedown")
    def scroll(event):
        nonlocal offset
        offset += page_size * (-1 if event.key_sequence[0].key == Keys.PageUp else 1)

    if callable(review):
        @keys.add("v")
        @keys.add("V")
        def toggle(event):
            nonlocal verbose, offset
            verbose, offset = not verbose, 0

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
    for key, _, action in actions:
        for letter in (key.upper(), key.lower()):
            keys.add(letter)(lambda event, value=action: event.app.exit(result=value))

    def body():
        nonlocal offset, page_size
        info = review(verbose) if callable(review) else review
        lines = []
        if info:
            for line in info.splitlines():
                style = "bold" if line and not line.startswith("    ") else ""
                for part in textwrap.wrap(lint.safe(line), width=width(), break_on_hyphens=False,
                                           subsequent_indent="    ") or [""]:
                    lines.append((style, part+"\n"))
        choices = []
        selected = 0
        for i, (_, label) in enumerate(options):
            prefix = "  " + (">" if i == index else " ") + f" [{i+1}] "
            if i == index:
                selected = len(choices)
            fragments = textwrap.wrap(lint.safe(label), width=width(), initial_indent=prefix,
                                      subsequent_indent=" "*len(prefix), break_on_hyphens=False)
            choices.extend(("bold ansicyan" if i == index else "", s+"\n") for s in fragments)

        commands = [("↑↓","Navigate"), ("Enter","Select"), *((k,label) for k,label,_ in actions)]
        if callable(review):
            commands.append(("V","Compact" if verbose else "Verbose"))
        commands.append(("Esc","Exit" if cancel == "exit" else "Back"))
        head = heading(title,progress)
        if len(title) + 2 > width() and not progress:
            head = [("bold", part+"\n") for part in textwrap.wrap(lint.safe(title),width=width(),
                    initial_indent="  ",subsequent_indent="    ",break_on_hyphens=False)]
        intro = banner()
        rows = (get_app().output.get_size().rows or 24)-2
        if rows-len(intro) < 13:
            intro = []
        rows -= len(intro)
        for attempt in range(2):
            footer = shortcuts(commands)
            space = rows - sum(t.count("\n") for _,t in head+footer) - 2
            menu_height = min(len(choices), max(1, space-min(6,len(lines))))
            page_size = max(1, space-menu_height-1)
            if len(lines) <= page_size or attempt:
                break
            commands.insert(-1, ("PgUp/Dn","Scroll"))
        if len(lines) > page_size:
            page_size = max(1,page_size-1)
            offset = min(max(offset,0), len(lines)-page_size)
            lines = lines[offset:offset+page_size]+[("ansiyellow", f"  {offset+1}–{offset+page_size} of {len(lines)}\n")]
        start = min(max(0,selected-menu_height//2), len(choices)-menu_height)
        cue = f"    ↑↓ {index+1} of {len(options)}" if menu_height < len(choices) else ""
        if lines:
            lines.append(("", "\n"))
        return intro + lines + head + [("ansicyan",cue+"\n")] + choices[start:start+menu_height] + [("", "\n")] + footer

    return run([text(body)], keys)


def confirm(title, *, review=None):
    return menu(title, [(True, "Yes"), (False, "No")], default=1, cancel=False, review=review)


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

    def prompt_heading():
        title = banner() + heading(name,progress)
        for i, (style, label) in enumerate(labels):
            title.append((style, ("  " if not i else " · ") + label))
        if description:
            help_text = "\n".join(wrapped(line) for line in description.splitlines())
            title.append(("", ("\n\n" if labels else "\n") + help_text))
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
    return run([text(prompt_heading), field, text(footer)], keys, field)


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
