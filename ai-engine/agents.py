"""Five rule-based QA assistants. None of them calls a model.

The class names, agent ids, statuses and event types say "agent" because API clients and
stored runs use them. What each one does:

- DefectRCAAgent, the RCA assistant: maps an error to a fixed diagnosis with if/else rules,
  or looks up a stored patch (qa-engine/remediation.py).
- RequirementAgent, the requirement assistant: fills a fixed test-scenario template.
- SecurityTestingAgent, the payload pattern checker: compares a given payload with fixed
  strings and regular expressions. It sends no HTTP request and is not a DAST scan; the DAST
  scan is the OWASP ZAP workflow (docs/DAST.md).
- ReportingAgent, the template release summary: puts the numbers it is given in a template.
- UIHealingAgent, the locator suggestion: compares the elements of an HTML snippet with a
  broken selector. VERIFIED means that exactly one element in the markup of this snippet
  matches; style sheets, sizes and page state are not checked. It changes no test and
  clicks nothing.
"""

import html
import json
import re
import secrets
from abc import ABC, abstractmethod
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from html.parser import HTMLParser
from typing import Any, NamedTuple

from app.core.ai_provider import AIProvider


# Upper bound for DOM snippets accepted by the locator suggestion. Larger input is
# rejected so a single request cannot tie up the server (see CodeQL py/polynomial-redos).
MAX_DOM_SNIPPET_CHARS = 100_000
_MAX_DOM_DEPTH = 64
_TEXT_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "span", "div", "a"})
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)


# Text kept per element. A longer text is never offered as a locator.
_MAX_KEPT_TEXT = 400
# White space as JavaScript's \s sees it, so names are compared the way Playwright does.
_JS_SPACES = re.compile("[ \t\n\r\v\f\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")
# Marks where a child element starts or ends inside a name. Styles decide whether a browser
# reads a space there, and style sheets are not read.
_EDGE = "\x00"
_NAMED_BY_CONTENT = frozenset({"button", "a", "summary", "label"})
# Children that add nothing but their text to the name of a button or link.
_PLAIN_CHILDREN = frozenset(
    "span b i em strong small u s mark code kbd sub sup font br wbr img picture source div p h1 h2 h3 h4 h5 h6 "
    "svg g path circle ellipse rect line polyline polygon use defs".split()
)
_NAMING_ATTRS = ("aria-label", "alt", "title", "value", "aria-labelledby", "aria-owns", "role")
_OPTIONAL_END_TAGS = frozenset("p li dt dd td th tr thead tbody tfoot option optgroup colgroup".split())
_BLOCK_TAGS = frozenset(
    "address article aside blockquote center details dialog dir div dl dt dd fieldset figcaption figure footer form "
    "h1 h2 h3 h4 h5 h6 header hgroup hr li main menu nav ol p pre search section summary table ul "
    "button tr td th thead tbody tfoot body html".split()
)
# A browser ends an open element of the first kind when one of the second kind starts.
_ENDED_BY = {
    "p": _BLOCK_TAGS - {"button"},
    "li": frozenset({"li"}),
    **dict.fromkeys(("dt", "dd"), frozenset({"dt", "dd"})),
    **dict.fromkeys(("option", "optgroup"), frozenset({"option", "optgroup"})),
    **dict.fromkeys(("td", "th", "tr"), frozenset("td th tr tbody thead tfoot".split())),
}
# The same the other way round: the open elements that a starting element may end.
_ENDS = {
    tag: tuple(
        outer for outer, tags in _ENDED_BY.items() if tag in tags and (outer, tag) not in {("tr", "td"), ("tr", "th")}
    )
    for tag in frozenset().union(*_ENDED_BY.values())
}
_SCOPES = frozenset({"button", "ul", "ol", "dl", "table", "select", "template"})
# Elements inside these are not part of the page that a locator searches.
_NOT_IN_PAGE = frozenset({"template", "noscript", "script", "style", "textarea", "title", "iframe", "select", "head"})
# A browser repeats these, with their attributes, when their tags do not nest.
_REPEATED_TAGS = frozenset("a b big code em font i nobr s small strike strong tt u".split())
# A button or link outside of these stays open when the next one starts inside.
_KEEPS_OPEN = _NOT_IN_PAGE | {"table", "td", "th", "caption"}
_NO_TEXT = frozenset({"template", "noscript", "script", "style"})
_FOREIGN = frozenset({"svg", "math"})
# Groups of tags whose innermost open element the collector looks up. No tag starts with "#".
_TAG_GROUPS = {"#scope": _SCOPES, "#keeps-open": _KEEPS_OPEN, "#no-text": _NO_TEXT, "#foreign": _FOREIGN}
_GROUPS_OF_TAG = {
    tag: tuple(group for group, tags in _TAG_GROUPS.items() if tag in tags)
    for tag in frozenset().union(*_TAG_GROUPS.values())
}
_HIDDEN_CLASSES = frozenset({"hidden", "hide", "d-none", "invisible", "is-hidden", "collapse"})
# Markup that HTMLParser and a browser may read differently.
_UNSURE_MARKUP = ("\x00", "<![", "<?", "--!>", "<!-->", "<!--->", "<plaintext", "<frameset", "shadowrootmode")


def _collapse_spaces(text: str) -> str:
    return _JS_SPACES.sub(" ", text.replace("\u200b", "").replace("\u00ad", ""))


def _normalize(text: str) -> str:
    """Clean a text or a name the way Playwright does before it compares."""
    return _collapse_spaces(text).strip(" ")


@dataclass(eq=False)
class _DomElement:
    tag: str
    attrs: dict[str, str]
    parent: "_DomElement | None" = field(default=None, repr=False)
    text: str = ""
    text_too_long: bool = False
    # Only for elements named by their content: the text with an _EDGE mark at each child.
    marked_text: str = ""
    # Names given by attributes of the children, such as the alt text of an icon.
    child_names: list[str] = field(default_factory=list)
    has_label: bool = False
    label_text: str = ""
    has_child: bool = False
    closed: bool = False
    # True when a child was still open at the end tag.
    uneven: bool = False
    hidden: bool = False
    # True when it is hidden with everything inside. Under "visibility: hidden" a child can still show itself.
    all_hidden: bool = False
    in_page: bool = True
    # True when the snippet does not show for certain what the content adds to the name.
    name_unsure: bool = False
    # True when even the content is not known for certain.
    content_unsure: bool = False
    # The innermost <label> around the element.
    label: "_DomElement | None" = field(default=None, repr=False)

    @property
    def leading_text(self) -> str | None:
        """The text of an element that has only text, e.g. <span>Text</span>."""
        return None if self.has_child or self.text_too_long else self.text.strip(" ")

    @property
    def named_by_content(self) -> bool:
        return self.tag in _NAMED_BY_CONTENT or "role" in self.attrs


# The only form of a declaration that is read: "property: value" in plain ASCII. A value holds words, numbers,
# short strings and matching brackets. Nothing in it can hide a ";" or start another kind of rule.
_STYLE_WORD = r"[a-z0-9 \t\r\n\f#%.,+*/_-]"
_STYLE_INSIDE = r"[a-z0-9 \t\r\n\f#%.,+*/_:?=&-]"  # Also the signs of an address.
_STYLE_STRING = r""""[a-z0-9 #%.,+*/_:?=&-]*"|'[a-z0-9 #%.,+*/_:?=&-]*'"""
_STYLE_BRACKETS = rf"\({_STYLE_INSIDE}*\)"
for _ in range(3):  # Up to four levels, as in repeat(2, minmax(0, calc(1px + (2px)))).
    _STYLE_BRACKETS = rf"\((?:{_STYLE_INSIDE}|{_STYLE_STRING}|{_STYLE_BRACKETS})*\)"
_PLAIN_DECLARATION = re.compile(
    rf"(-{{0,2}}[a-z][a-z0-9_-]*)[ \t\r\n\f]*:((?:{_STYLE_WORD}|{_STYLE_STRING}|{_STYLE_BRACKETS})+)"
    r"(![ \t\r\n\f]*important)?"
)
_CSS_SPACES = " \t\n\r\f"
_CSS_WIDE = frozenset({"inherit", "initial", "unset", "revert", "revert-layer"})
# For each property that can hide an element: the values that do, and all values that are read.
# "opacity" is not here: Playwright finds, names and clicks an element with "opacity: 0".
_HIDING_PROPERTIES = {
    "display": (
        "none table-column table-column-group",
        _CSS_WIDE
        | frozenset(
            "none contents block inline inline-block flow-root flex inline-flex grid inline-grid table inline-table "
            "list-item table-row table-cell table-caption table-column table-column-group table-row-group "
            "table-header-group table-footer-group".split()
        ),
    ),
    "visibility": ("hidden collapse", _CSS_WIDE | {"visible", "hidden", "collapse"}),
    "content-visibility": ("hidden", _CSS_WIDE | {"visible", "auto", "hidden"}),
}


def _read_style(style: str) -> dict[str, str] | None:
    """The values of the hiding properties in an inline style, or None when the style is not plain.

    Only a list of plain "property: value" pairs is read. Comments, "@" rules, braces, escapes, other
    alphabets and values not listed above give None, because a browser may read them in another way.
    So does "content", which can replace what is inside the element or its name.
    As in a browser, the last value counts, and "!important" beats a later value without it.
    """
    if not style.isascii() or "/*" in style:
        return None
    found: dict[str, tuple[bool, str]] = {}
    for part in style.lower().split(";"):
        declaration = part.strip(_CSS_SPACES)
        if not declaration:
            continue
        plain = _PLAIN_DECLARATION.fullmatch(declaration)
        value = plain.group(2).strip(_CSS_SPACES) if plain else ""
        if plain is None or not value:
            return None
        name, important = plain.group(1), plain.group(3) is not None
        if name == "content":
            return None
        if name != "all" and name not in _HIDING_PROPERTIES:
            continue
        if value not in (_CSS_WIDE if name == "all" else _HIDING_PROPERTIES[name][1]):
            return None
        for key in _HIDING_PROPERTIES if name == "all" else [name]:
            if important or not found.get(key, (False, ""))[0]:
                found[key] = (important, value)
    return {name: value for name, (_, value) in found.items()}


def _hidden_state(tag: str, attrs: dict[str, str], parent: _DomElement | None) -> tuple[bool, bool]:
    """Whether the element looks hidden, and whether everything inside it is hidden too."""
    hidden = parent is not None and parent.hidden
    if parent is not None:
        if parent.all_hidden or (parent.tag == "details" and "open" not in parent.attrs and tag != "summary"):
            return True, True
    if not attrs:
        return hidden or tag == "dialog", tag == "dialog"
    style = _read_style(attrs["style"]) if "style" in attrs else {}
    if (
        style is None
        or any(key in attrs for key in ("hidden", "inert", "popover"))
        or attrs.get("aria-hidden", "").strip().lower() == "true"
        or (tag == "dialog" and "open" not in attrs)
        or (tag == "input" and attrs.get("type", "").lower() == "hidden")
        or any(style.get(name) in _HIDING_PROPERTIES[name][0].split() for name in ("display", "content-visibility"))
        or not _HIDDEN_CLASSES.isdisjoint(attrs.get("class", "").lower().split())
    ):
        return True, True
    visibility = style.get("visibility", "inherit")
    if visibility in {"hidden", "collapse"}:
        return True, False
    return hidden and visibility not in {"visible", "initial"}, False


class _Position(NamedTuple):
    """How much of each stream of the collector was written at one moment."""

    text: int
    marked: int
    pieces: int
    names: int


class _DomCollector(HTMLParser):
    """Linear-time HTML tokenizer that records elements with their attributes and text.

    Replaces backtracking regexes over untrusted DOM snippets. Character references are
    decoded, because a locator is compared with the decoded text of the page.

    An element's content is one range of the document. So every text, mark and name is
    written once to a stream, each element keeps where its content starts and ends, and
    ``close`` cuts the kept part out. No step visits all open elements, so nesting does not
    multiply the work.
    Own state must not reuse HTMLParser's private names: ``_pending`` is its feed
    buffer since Python 3.13.x, and overwriting it crashed ``feed()``.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[_DomElement] = []
        # True when nesting is too deep, or an end tag may be ignored by a browser.
        self.tree_unsure = False
        # True when the tags do not nest, so a browser may build another tree than this one.
        self.misnested = False
        self._open: list[_DomElement] = []
        # For a tag or a group of tags: the indexes in _open of the elements that have it.
        self._open_at: dict[str, list[int]] = {}
        # Indexes in _open of the elements that are not marked as uneven.
        self._even: list[int] = []
        self._ranges: list[tuple[_DomElement, _Position, _Position]] = []
        self._starts: list[_Position] = []
        # The streams: the text with single spaces, and the text with a mark at each child.
        self._text: list[str] = []
        self._text_size = 0
        self._marked: list[str] = []
        self._marked_size = 0
        # For each piece of text: its start and end in the marked stream, and whether its
        # first space was left out of the text stream because that ended with a space.
        self._piece_starts: list[int] = []
        self._piece_ends: list[int] = []
        self._piece_lost_space: list[bool] = []
        # Names given by attributes, where the names of the same element end, and where it starts.
        self._names: list[str] = []
        self._name_group_ends: list[int] = []
        self._name_marks: list[int] = []
        # Places in the marked stream of the last child that is not plain, and of the last hidden text.
        self._last_not_plain = -1
        self._last_hidden_text = -1

    def _innermost(self, tag_or_group: str) -> int:
        """Index of the innermost open element with the tag, or -1."""
        indexes = self._open_at.get(tag_or_group)
        return indexes[-1] if indexes else -1

    def _position(self) -> _Position:
        return _Position(self._text_size, self._marked_size, len(self._piece_starts), len(self._names))

    def _add_mark(self, mark: str) -> None:
        self._marked.append(mark)
        self._marked_size += len(mark)

    def _new_element(self, tag: str, attrs: list[tuple[str, str | None]]) -> _DomElement:
        kept: dict[str, str] = {}
        for key, value in attrs:
            kept.setdefault(key.lower(), value or "")  # A browser keeps the first of two equal attributes.
        parent = self._open[-1] if self._open else None
        hidden, all_hidden = _hidden_state(tag, kept, parent)
        el = _DomElement(tag=tag, attrs=kept, parent=parent, hidden=hidden, all_hidden=all_hidden)
        if parent is not None and parent.hidden and not hidden:
            self._last_hidden_text = self._marked_size  # An outer name leaves out all of the hidden parent.
        if parent is not None:
            parent.has_child = True
            el.in_page = parent.in_page and parent.tag not in _NOT_IN_PAGE
            el.label = parent if parent.tag == "label" else parent.label
        names = [kept[key] for key in _NAMING_ATTRS if kept.get(key, "").strip()] if kept else []
        if names:
            self._names += names
            self._name_group_ends += [len(self._names)] * len(names)
            self._name_marks += [self._marked_size] * len(names)
        # The text of a child with "display: contents" is in the name only when it has a size.
        if names or tag not in _PLAIN_CHILDREN or "contents" in kept.get("style", "").lower():
            self._last_not_plain = self._marked_size
        self._add_mark(" " if tag == "br" else _EDGE)
        self.elements.append(el)
        return el

    def _open_element(self, el: _DomElement) -> None:
        index = len(self._open)
        self._open.append(el)
        self._starts.append(self._position())
        self._even.append(index)
        for key in (el.tag, *_GROUPS_OF_TAG.get(el.tag, ())):
            self._open_at.setdefault(key, []).append(index)

    def _close(self, index: int) -> None:
        """Close the open element at ``index`` and those inside it that have no end tag."""
        if len(self._open) > index + 1:
            self._open[index].name_unsure = self._open[index].uneven = True
        self._end_ranges(index)

    def _end_ranges(self, index: int) -> None:
        """Take the element at ``index`` and those inside it from the open ones: their content ends here."""
        end = self._position()
        while len(self._open) > index:
            el, start = self._open.pop(), self._starts.pop()
            for key in (el.tag, *_GROUPS_OF_TAG.get(el.tag, ())):
                self._open_at[key].pop()
            if el.named_by_content and (
                self._last_not_plain >= start.marked
                # Hidden text is not part of the name.
                or (self._last_hidden_text >= start.marked and not el.hidden)
            ):
                el.name_unsure = True
            self._ranges.append((el, start, end))
        while self._even and self._even[-1] >= index:
            self._even.pop()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"button", "a"}:
            # A browser ends an open button before the next one starts, and a link before the next link.
            index = self._innermost(tag)
            if index > self._innermost("#keeps-open"):
                self.misnested = True
                self._close(index)
        if tag in _ENDS:
            index = max(self._innermost(outer) for outer in _ENDS[tag])
            if index > self._innermost("#scope"):
                self.misnested = True
                while self._even and self._even[-1] > index:
                    self._open[self._even.pop()].uneven = True
        el = self._new_element(tag, attrs)
        # Up to this many open elements share a text, so nesting depth is capped.
        if tag in _VOID_TAGS:
            el.closed = True
        elif len(self._open) < _MAX_DOM_DEPTH:
            self._open_element(el)
        else:
            self.tree_unsure = True

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID_TAGS or tag in _FOREIGN or self._innermost("#foreign") >= 0:
            self._new_element(tag, attrs).closed = True
        else:
            # HTML ignores the slash in <div/>: the element stays open.
            self.misnested = True
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        index = self._innermost(tag)
        if index >= 0:
            for el in self._open[index + 1 :]:
                if el.tag not in _OPTIONAL_END_TAGS:
                    self.misnested = True
                    el.content_unsure = True
            if len(self._open) > index + 1 and tag not in _BLOCK_TAGS:
                self.tree_unsure = True
            self._open[index].closed = True
            self._close(index)
            self._add_mark(_EDGE)
        elif tag in {"p", "br"}:
            # A browser adds an empty element here.
            self.misnested = True
            self._add_mark(_EDGE)

    def handle_data(self, data: str) -> None:
        if not self._open or self._innermost("#no-text") >= 0:
            return
        data = _collapse_spaces(data)
        inner = self._open[-1]
        if data != " ":
            if inner.tag in {"table", "thead", "tbody", "tfoot", "tr"}:
                self.misnested = True  # A browser moves this text out of the table.
            if inner.hidden:
                self._last_hidden_text = self._marked_size
        if not data:
            return
        self._piece_starts.append(self._marked_size)
        self._add_mark(data)
        self._piece_ends.append(self._marked_size)
        lost_space = data[0] == " " and bool(self._text) and self._text[-1][-1] == " "
        self._piece_lost_space.append(lost_space)
        if lost_space:
            data = data[1:]
        if data:
            self._text.append(data)
            self._text_size += len(data)

    def close(self) -> None:
        """Finish parsing and give every element its texts and the names of its children."""
        super().close()
        self._end_ranges(0)
        text, marked = "".join(self._text), "".join(self._marked)
        for el, start, end in self._ranges:
            kept = text[start.text : min(end.text, start.text + _MAX_KEPT_TEXT + 1)]
            if start.pieces < end.pieces and self._piece_lost_space[start.pieces]:
                kept = " " + kept
            el.text, el.text_too_long = kept[:_MAX_KEPT_TEXT], len(kept) > _MAX_KEPT_TEXT
            if el.named_by_content:
                self._set_name_parts(el, start, end, marked)

    def _set_name_parts(self, el: _DomElement, start: _Position, end: _Position, marked: str) -> None:
        last_name, last_mark = end.names, end.marked
        if end.names - start.names > 20:
            # Names are kept up to the element that gives the 20th.
            last_name = min(end.names, self._name_group_ends[start.names + 19])
            if last_name < end.names:
                el.content_unsure = True
                last_mark = self._name_marks[last_name]
        el.child_names = self._names[start.names : last_name]
        limit = start.marked + _MAX_KEPT_TEXT
        if end.marked > limit:
            el.content_unsure = True
        if last_mark > limit:
            # The piece of text that crosses the limit counts, but no more of it than a name can use.
            piece = bisect_right(self._piece_starts, limit) - 1
            piece_end = self._piece_ends[piece] if piece >= 0 else 0
            last_mark = min(max(limit, piece_end), limit + _MAX_KEPT_TEXT, last_mark)
        el.marked_text = marked[start.marked : last_mark]


class _Words(NamedTuple):
    """The words of one name."""

    words: frozenset[str]
    # Also two or three words in a row as one: "signin" in a selector is "Sign In" on the page.
    with_joined: frozenset[str]
    in_order: tuple[str, ...]
    # The numbers and single letters in order, each with the word before it: "row-2-seat-B".
    marks: tuple[tuple[str, str], ...]
    # The number in "v2" is a version: it may be missing in one of two names, but not differ.
    versions: frozenset[str]

    @property
    def marks_key(self) -> str:
        """The marks as one entry of the word index."""
        return f"marks {self.marks}"


class _WordIndex:
    """Finds the rows that have some words, without a loop over the rows for each search.

    A set of rows is one integer with a bit per row. Only the words in ``vocabulary`` can
    be searched.
    """

    def __init__(self, vocabulary: set[str] | frozenset[str]) -> None:
        self._vocabulary = vocabulary
        self._rows_with: dict[str, list[int]] = {}
        self._sets: dict[str, int] = {}
        self._size = 0

    def add_row(self, words: set[str] | frozenset[str]) -> None:
        for word in words & self._vocabulary:
            self._rows_with.setdefault(word, []).append(self._size)
        self._size += 1

    def rows(self, numbers: list[int]) -> int:
        bits = bytearray(self._size // 8 + 1)
        for number in numbers:
            bits[number >> 3] |= 1 << (number & 7)
        return int.from_bytes(bits, "little")

    def with_word(self, word: str) -> int:
        if word not in self._sets:
            self._sets[word] = self.rows(self._rows_with.get(word, []))
        return self._sets[word]

    def with_all(self, words: set[str] | frozenset[str]) -> int:
        found = (1 << self._size) - 1
        for word in words:
            found &= self.with_word(word)
        return found


def _is_list_option(el: _DomElement) -> bool:
    """True for an option directly in a <select> of the page, or in one of its groups."""
    outer = el.parent
    if outer is not None and outer.tag == "optgroup":
        outer = outer.parent
    return el.tag == "option" and outer is not None and outer.tag == "select" and outer.in_page and not el.uneven


class _Snippet:
    """The elements of an HTML snippet, with counts of the texts and attributes locators use.

    ``readable`` is False when a browser may read the markup in another way. Then no count
    can be trusted.
    """

    def __init__(self, dom_snippet: str) -> None:
        source = dom_snippet.replace("\r\n", "\n").replace("\r", "\n")
        collector = _DomCollector()
        collector.feed(source)
        collector.close()
        self.elements = collector.elements
        self._words: dict[str, _Words] = {}
        lowered = source.lower()
        self.readable = not (
            collector.tree_unsure
            or any(mark in lowered for mark in _UNSURE_MARKUP)
            or source.count("<!--") != source.count("-->")
            or source.rfind("<") > source.rfind(">")
        )
        self.misnested = collector.misnested
        self._set_label_texts()

        self.test_ids = Counter(el.attrs["data-testid"] for el in self.elements if "data-testid" in el.attrs)
        # Without a doctype a browser ignores the case of an id.
        self.ids = Counter(el.attrs["id"].lower() for el in self.elements if "id" in el.attrs)
        self.placeholders = Counter(el.attrs["placeholder"] for el in self.elements if "placeholder" in el.attrs)
        # Playwright takes the innermost element with the text, not its parents.
        own_texts = {id(el): _text_for_locator(el) for el in self.elements}
        texts = dict(own_texts)
        for el in self.elements:
            if el.parent is not None and texts[id(el)] and texts[id(el)] == own_texts[id(el.parent)]:
                texts[id(el.parent)] = ""
        self.texts = Counter(text for text in texts.values() if text)
        self.button_names: Counter[str] = Counter()
        self.unsure_buttons: list[_DomElement] = []
        self.button_name_of: dict[int, str] = {}
        for el in self.elements:
            if _may_have_role(el, "button"):
                name = _role_name(el, "button")
                if name is None:
                    self.unsure_buttons.append(el)
                else:
                    self.button_names[name] += 1
                    self.button_name_of[id(el)] = name

    def is_only_match(self, candidate: dict[str, Any], action: str) -> bool:
        """True when the locator surely matches one element of the snippet and no other.

        An option of a list counts only by its test id and for an action that reads it.
        """
        el = candidate["element"]
        if not self.readable or candidate["match_count"] != 1:
            return False
        if _is_list_option(el):
            return action in _READING_ACTIONS and candidate["type"] == "TEST_ID"
        if not el.in_page:
            return False
        if el.tag in _REPEATED_TAGS and (el.uneven or not el.closed):
            return False
        if candidate["type"] == "ACCESSIBLE_ROLE":
            return not self._may_name_an_unsure_button(candidate["name"])
        return candidate["type"] != "TEXT" or not self.misnested

    def words_of(self, name: str) -> _Words:
        """The words of a name. Kept, because nested elements share their names."""
        if name not in self._words:
            parts = _split_words(name)
            joined = {"".join(parts[i : i + size]) for size in (2, 3) for i in range(len(parts) - size + 1)}
            with_joined = frozenset(parts) | joined
            self._words[name] = _Words(frozenset(parts), with_joined, tuple(parts), *_marks_and_versions(name))
        return self._words[name]

    def may_be_named(self, el: _DomElement, name: str) -> bool:
        """False only when the element, whose name is not settled, surely has another name."""
        known = self._known_words(el)
        return known is None or self.words_of(name).words <= known

    def _known_words(self, el: _DomElement) -> frozenset[str] | None:
        """The words an unsettled name can have, or None when it can have any."""
        if el.content_unsure or el.has_label or "aria-labelledby" in el.attrs or "aria-owns" in el.attrs:
            return None
        known = [
            el.attrs.get(key, "") for key in ("aria-label", "title", "alt", "value", "type", "placeholder")
        ] + el.child_names
        known += [el.marked_text.replace(_EDGE, gap) for gap in ("", " ")]
        return frozenset().union(*(self.words_of(text).words for text in known if text))

    @cached_property
    def _unsure_button_words(self) -> _WordIndex | None:
        """The words of the buttons with an unsettled name, or None when one can have any name."""
        index = _WordIndex(frozenset().union(*(self.words_of(name).words for name in self.button_names)))
        for el in self.unsure_buttons:
            known = self._known_words(el)
            if known is None:
                return None
            index.add_row(known)
        return index

    def _may_name_an_unsure_button(self, name: str) -> bool:
        index = self._unsure_button_words
        return index is None or index.with_all(self.words_of(name).words) != 0

    def _set_label_texts(self) -> None:
        by_id = {el.attrs["for"]: el for el in reversed(self.elements) if el.tag == "label" and el.attrs.get("for")}
        for el in self.elements:
            if el.tag in {"input", "select", "textarea", "button"}:
                label = el.label or by_id.get(el.attrs.get("id", ""))
                if label is not None:
                    el.has_label, el.label_text = True, label.text.strip(" ")


# --- Locator suggestion: does an element carry the name in the broken selector? ---

_MAX_SELECTOR_CHARS = 2_000
_MAX_FAILURE_CHARS = 10_000
_MAX_NAME_CHARS = 200
# Fixed score and resilience per locator type. Not measured.
_LOCATOR_SCORES = {
    "TEST_ID": (0.98, "HIGH"),
    "ACCESSIBLE_ROLE": (0.95, "HIGH"),
    "PLACEHOLDER": (0.92, "HIGH"),
    "ID": (0.85, "MEDIUM"),
    "TEXT": (0.80, "MEDIUM"),
}
_WIDGET_WORDS = {
    "btn": "clickable",
    "button": "clickable",
    "submit": "clickable",
    "link": "clickable",
    "input": "field",
}
_STYLE_WORDS = frozenset(
    {"primary", "secondary", "danger", "outline", "lg", "sm", "md", "xl", "active", "disabled"}
) | frozenset(_WIDGET_WORDS)
# Also words that turn a name around. An element whose own name has one of these words is suggested only when the broken selector
# or the failure text has the same word.
_DESTRUCTIVE_WORDS = frozenset(
    {
        "cancel",
        "clear",
        "close",
        "deactivate",
        "decline",
        "delete",
        "destroy",
        "disable",
        "discard",
        "don",
        "dont",
        "erase",
        "logout",
        "no",
        "non",
        "not",
        "purge",
        "refund",
        "reject",
        "remove",
        "reset",
        "revoke",
        "terminate",
        "uninstall",
        "unsubscribe",
        "void",
        "wipe",
        "withdraw",
    }
)
# Words that tell one field from the next: "last-name" is not "name", "confirm-email" is not "email".
_FIELD_QUALIFIERS = frozenset(
    "arrival billing confirm confirmation current departure end first from last max middle min new old repeat return "
    "shipping start to verify".split()
)
_CLICKABLE_ROLES = frozenset({"button", "link", "menuitem", "tab"})
_FIELD_ROLES = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})
_CHOICE_ROLES = frozenset({"checkbox", "radio", "switch", "slider", "listbox"})
_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"|`([^`]*)`")


def _split_words(text: str) -> list[str]:
    """Lower-case words and numbers of a name; 'searchFlights-btn' gives search, flights, btn."""
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", html.unescape(text))
    found = re.findall(r"[^\W\d_]+|\d+", spaced.lower())
    return [word for word in found if len(word) > 1 or word.isdigit()]


_NOT_A_MARK = re.compile(
    r"\(?\b(?:e\.g\.|i\.e\.).*"  # An example: "Flight (e.g. QA-101)".
    r"|(?<=[^\W\d_])['\u2019](?=[^\W\d_])"  # "Don't"
    r"|(?:^|(?<=\s))(?:[Aa]|I)(?=\s+[a-z])",  # "Select a seat"
    re.DOTALL,
)
_MARK_PARTS = re.compile(r"(?<![^\W_])v(\d+)(?![^\W_])|([^\W\d_]+)|(\d+)")


def _marks_and_versions(name: str) -> tuple[tuple[tuple[str, str], ...], frozenset[str]]:
    """The numbers and single letters that tell "seat-12" from "seat-13", and the versions such as "v2"."""
    marks, versions, before = [], set(), ""
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", _NOT_A_MARK.sub("", html.unescape(name)))
    for version, word, number in _MARK_PARTS.findall(spaced.lower()):
        if version:
            versions.add(version)
        elif number or len(word) == 1:
            marks.append((before, number or word))
        elif word not in _WIDGET_WORDS:
            before = word
    return tuple(marks), frozenset(versions)


@dataclass
class _Step:
    """What one step of a selector says about an element."""

    names: list[str] = field(default_factory=list)
    classes: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    # The tag or role; empty when the step gives none.
    tags: frozenset[str] = frozenset()


@dataclass
class _Target:
    """What a selector says about its element: names to look for, the kind of element and where it is."""

    step: _Step = field(default_factory=_Step)
    kind: str | None = None
    # The steps before the last one: elements around the target.
    around: list[_Step] = field(default_factory=list)
    # False when the selector has a form that is not read for certain.
    clear: bool = True

    @property
    def names(self) -> list[str]:
        return self.step.names + self.step.classes + self.step.texts

    def words(self) -> set[str]:
        return {word for name in self.names for word in _split_words(name)}

    def has_names(self) -> bool:
        return any(step.names or step.classes or step.texts for step in [*self.around, self.step])

    def inside(self, outer: "_Target") -> "_Target":
        around = [*outer.around, outer.step, *self.around]
        return _Target(self.step, self.kind, around, self.clear and outer.clear)


_CODE_STRING = r"""'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|`(?:[^`\\]|\\.)*`"""
_CODE_REGEX = r"/(?:[^/\\]|\\.)+/[a-z]*"
_CODE_CALL = re.compile(
    rf"\s*(?:\.\s*)?(\w+)\(\s*(?:({_CODE_STRING}|{_CODE_REGEX}|\d+)\s*)?(?:,\s*)?"
    rf"(?:(\{{(?:[^{{}}'\"`]|{_CODE_STRING})*\}})\s*)?(?:,\s*)?\)"
)
_CODE_OPTION = re.compile(rf"\s*(\w+)\s*:\s*({_CODE_STRING}|{_CODE_REGEX}|true|false|\d+)\s*(?:,|$)")
_CODE_START = re.compile(r"(?:await\s+)?(?:(?:(?:this|self)\.)?page\s*\.\s*)?(?=(?:getBy[A-Z]\w*|locator)\()")
_CODE_END = re.compile(r"\s*(?:[;.]\s*)?|\s+to be .*", re.DOTALL)
_LOOKS_LIKE_CODE = re.compile(r"\b(?:getBy[A-Z]\w*|get_by_\w+|locator|frameLocator|frame_locator)\(")
_PLAIN_REGEX = re.compile(r"/\^?([\w\s&,'!-]+)\$?/i?")
_NAMING_CALLS = {
    "getByRole",
    "getByText",
    "getByTestId",
    "getByLabel",
    "getByPlaceholder",
    "getByAltText",
    "getByTitle",
}
_ROLE_TAGS = {"listitem": "li", "row": "tr", "cell": "td", "list": "ul", "navigation": "nav"}
# The functions of XPath and the pseudo-classes of CSS that say nothing about another element.
_STEP_FUNCTIONS = frozenset(
    "contains starts-with ends-with normalize-space string text not has-text text-is "
    "nth-child nth-last-child nth-of-type nth-last-of-type".split()
)
_UNREAD_IN_STEP = re.compile(
    r"\\|!=|\sor\s|\[[^\]]*(?:\[|/|::)"  # An escape, "or", or a condition on another element.
    r"|\]\s*\[\s*(?!1\s*\])(?:\d|last|position)"  # The second of the elements that fit.
)


def _code_text(literal: str) -> str | None:
    """The text of a string or of a regular expression that is only a text; None for any other."""
    if literal.startswith("/"):
        plain = _PLAIN_REGEX.fullmatch(literal)
        return plain.group(1) if plain else None
    if literal[0] not in "'\"`" or (literal[0] == "`" and "${" in literal):
        return None
    return re.sub(r"\\(.)", r"\1", literal[1:-1], flags=re.DOTALL)


def _read_calls(text: str) -> list[tuple[str, str, dict[str, str]]] | None:
    """The calls of a Playwright locator, e.g. ("getByRole", "'button'", {"name": "'Pay'"}); None when unclear."""
    start = _CODE_START.match(text)
    if not start:
        return None
    # Failure texts may repeat an XPath with the same quotes inside and outside.
    raw = re.fullmatch(r"locator\((['\"])(//.*)\1\)", text[start.end() :].strip())
    if raw and f"{raw.group(1)})." not in raw.group(2):
        return [("locator", "`" + raw.group(2).replace("\\", "\\\\").replace("`", "\\`") + "`", {})]
    calls: list[tuple[str, str, dict[str, str]]] = []
    position = start.end()
    while not _CODE_END.fullmatch(text, position):
        call = _CODE_CALL.match(text, position)
        if not call or (calls and calls[-1][0] in _ACTIONS):
            return None
        options: dict[str, str] = {}
        inside, at = (call.group(3) or "{}")[1:-1].rstrip(), 0
        while at < len(inside):
            option = _CODE_OPTION.match(inside, at)
            if not option:
                return None
            options[option.group(1)] = option.group(2)
            at = option.end()
        calls.append((call.group(1), call.group(2) or "", options))
        position = call.end()
    return calls


def _read_code(text: str) -> _Target:
    """The target of a Playwright locator: the last call that finds an element, inside the ones before it."""
    unclear = _Target(clear=False)
    calls = _read_calls(text)
    if calls is None:
        return unclear
    target: _Target | None = None
    for method, argument, options in calls:
        value = _code_text(argument) if argument else None
        if target is not None:
            if method in _ACTIONS or method in {"first", "last"} or (method == "nth" and argument == "0"):
                continue
            if method == "filter" and not argument and set(options) == {"hasText"}:
                has_text = _code_text(options["hasText"])
                if has_text is None:
                    return unclear
                target.step.texts.append(has_text)
                continue
        if value is None:
            return unclear
        if method == "locator" and set(options) <= {"hasText"}:
            found = _parse_target(value) if not _LOOKS_LIKE_CODE.search(value) else unclear
            extra = options.get("hasText")
        elif method in _NAMING_CALLS and set(options) <= {"exact"} | (
            {"name", "level"} if method == "getByRole" else set()
        ):
            found, extra = _read_naming_call(method, value), options.get("name")
        else:
            return unclear
        if extra is not None:
            extra_text = _code_text(extra)
            if extra_text is None:
                return unclear
            found.step.texts.append(extra_text)
        target = found if target is None else found.inside(target)
    return target or unclear


def _read_naming_call(method: str, value: str) -> _Target:
    if method == "getByRole":
        role = value.lower()
        kind = "clickable" if role in _CLICKABLE_ROLES else "field" if role in _FIELD_ROLES | _CHOICE_ROLES else "other"
        return _Target(_Step(tags=frozenset({role, _ROLE_TAGS.get(role, role)})), kind)
    if method == "getByTestId":
        return _Target(_Step(names=[value]))
    return _Target(_Step(texts=[value]), "field" if method in {"getByLabel", "getByPlaceholder"} else None)


def _split_steps(selector: str) -> list[tuple[str, str]] | None:
    """The steps of a CSS or XPath selector, each with the signs before it; None when a quote or bracket is open."""
    steps, signs, current, quote, depth = [], "", "", "", 0
    for char in selector:
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif depth == 0 and char in "/>+~|, \t\n":
            if current:
                steps.append((signs, current))
                signs = current = ""
            signs += char
            continue
        current += char
    if current:
        steps.append((signs, current))
    return None if quote or depth else steps


def _parse_target(selector: str) -> _Target:
    """Read the element name and kind out of a CSS, XPath or Playwright selector.

    Position, tag, type and style classes are not a name. The steps before the last one say
    where the element is. A form that is not read for certain gives a target that is not clear.
    """
    text = selector[:_MAX_SELECTOR_CHARS].strip()
    if _LOOKS_LIKE_CODE.search(_QUOTED.sub("''", text)) or _CODE_START.match(text):
        return _read_code(text)
    if ">>" in text:
        parts = [_parse_target(part) for part in text.split(">>")]
        target = parts[0]
        for part in parts[1:]:
            target = part.inside(target)
        # A part such as "nth=1" gives no name and picks among the elements before it.
        in_a_text = any(">>" in quoted.group(0) for quoted in _QUOTED.finditer(text))
        target.clear = target.clear and target.step != _Step() and not in_a_text
        return target
    engine = re.match(r"([A-Za-z][\w:-]*)=", text)
    if engine:
        value = text[engine.end() :]
        if engine.group(1) in {"css", "xpath"}:
            return _read_steps(value.strip())
        if engine.group(1) == "text":
            return _Target(_Step(texts=[value.strip("'\"")]), clear=not value.startswith("/"))
        return _Target(_Step(names=[value.strip("'\"")]), clear=engine.group(1) in {"id", "data-testid"})
    return _read_steps(text)


def _read_steps(text: str) -> _Target:
    """The target of a CSS or XPath selector: its last step, inside the ones before it."""
    group = re.fullmatch(r"\((.*)\)(?:\[\s*1\s*\])?", text, re.DOTALL)
    steps = _split_steps(group.group(1) if group else text)
    if not steps or any(step.startswith("(") for _, step in steps):
        return _Target(clear=False)
    target = _Target()
    for number, (signs, step) in enumerate(steps):
        found = _read_step(step)
        # "a, b" is either of two; "a + b" and "a/.." are not one inside the other.
        found.clear = found.clear and not (number and set(signs) & set("+~|,"))
        target = found.inside(target) if number else found
    return target


def _read_step(step: str) -> _Target:
    axis = re.match(r"([a-z-]+)::", step)
    clear = step not in {".", ".."} and (
        not axis or axis.group(1) in {"child", "descendant", "descendant-or-self", "self"}
    )
    step = step[axis.end() :] if axis else step
    step = re.sub(r":?not\([^()]*(?:\([^()]*\)[^()]*)*\)", " ", step)
    bare = _QUOTED.sub("''", step)
    clear = clear and not _UNREAD_IN_STEP.search(bare) and set(re.findall(r"([\w$-]+)\(", bare)) <= _STEP_FUNCTIONS
    typed = re.search(r"[@\[]\s*(?:type|role)\s*=\s*['\"]?([\w-]+)['\"]?", step)
    if typed:
        step = step.replace(typed.group(0), " ")
    outside = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", _QUOTED.sub(" ", step))
    tag = re.match(r"[A-Za-z][\w-]*", outside)
    tag_name = tag.group(0).lower() if tag else ""
    clear = clear and tag_name not in {"iframe", "frame"}

    found = _Step(tags=frozenset({tag_name} if tag_name else ()))
    values: list[tuple[str, str]] = []
    end = 0
    for quoted in _QUOTED.finditer(step):
        attribute = re.search(r"[@\[]\s*([\w-]+)\s*(?:[*^$~|]?=|,)\s*$", step[end : quoted.start()])
        values.append((attribute.group(1).lower() if attribute else "", "".join(quoted.groups(""))))
        end = quoted.end()
    values += re.findall(r"\[\s*([\w-]+)\s*[*^$~|]?=\s*([\w-]+)\s*\]", step)
    values += [("class" if sign == "." else "id", name) for sign, name in re.findall(r"([#.])([\w-]+)", outside)]
    kind = None
    for attribute_name, value in values:
        for name in value.split() if attribute_name == "class" else [value]:
            words = _split_words(name)
            kind = kind or next((_WIDGET_WORDS[word] for word in words if word in _WIDGET_WORDS), None)
            # A name made only of style or widget words ("btn-primary", "active") names no element.
            if set(words) - _STYLE_WORDS or _marks_and_versions(name)[0]:
                place = found.classes if attribute_name == "class" else found.names if attribute_name else found.texts
                place.append(name)
    if tag_name in {"button", "a"}:
        kind = "clickable"
    elif tag_name in {"input", "textarea", "select"}:
        clickable = typed is not None and typed.group(1).lower() in {"submit", "button", "reset"}
        kind = "clickable" if clickable else "field"
    return _Target(found, kind, clear=clear)


def _expected_targets(broken_selector: str, failure_message: str, target_action: str) -> list[_Target]:
    """Every named target in the broken selector and in the 'waiting for ...' lines of the failure text."""
    targets = [_parse_target(broken_selector)]
    for line in (failure_message or "")[:_MAX_FAILURE_CHARS].splitlines():
        waiting = re.search(r"(?:waiting for|Locator:)\s", line)
        if waiting:
            rest = line[waiting.end() :]
            target = _parse_target(rest)
            # A line such as "waiting for element to be visible, enabled and stable" names no element.
            if target.clear or re.search(r"[#.@\[][A-Za-z]|//|\w\(", rest):
                targets.append(target)
    # Not press: Playwright also presses keys on buttons and links.
    if (target_action or "").strip().lower().startswith(("fill", "type", "presssequentially")):
        for target in targets:
            target.kind = target.kind or "field"
    return [target for target in targets if target.has_names() or not target.clear]


def _is_editable(el: _DomElement) -> bool:
    return el.attrs.get("contenteditable", "false").lower() in {"", "true", "plaintext-only"}


def _element_kind(el: _DomElement) -> str:
    role = el.attrs.get("role", "").lower()
    if el.tag in {"button", "a"} or role in _CLICKABLE_ROLES:
        return "clickable"
    if el.tag == "input" and el.attrs.get("type", "").lower() in {"button", "submit", "reset", "image"}:
        return "clickable"
    if el.tag in {"input", "textarea", "select"} or role in _FIELD_ROLES or _is_editable(el):
        return "field"
    return "other"


def _choice_role(el: _DomElement) -> str:
    """The role of a control such as a checkbox, native or custom; empty for any other element."""
    role = el.attrs.get("role", "").strip()
    if not role and el.tag == "input":
        kind = el.attrs.get("type", "").strip().lower()
        return "slider" if kind == "range" else kind if kind in {"checkbox", "radio"} else ""
    if not role and el.tag == "select":
        return "listbox" if "multiple" in el.attrs or el.attrs.get("size", "") not in {"", "0", "1"} else ""
    return role if role in _CHOICE_ROLES else ""


def _element_kinds(el: _DomElement) -> set[str]:
    """The kind of the element. A custom choice control, such as <div role="checkbox">, is a field too."""
    return {_element_kind(el), "field"} if _choice_role(el) else {_element_kind(el)}


def _role_doubt(targets: list[_Target], el: _DomElement) -> bool:
    """True when a choice control, or an element found for one, has not surely the wanted role."""
    role = _choice_role(el)
    if role and _element_kind(el) != "field" and any(target.kind == "field" for target in targets):
        return any(role not in target.step.tags for target in targets if target.kind == "field")
    others = (_CHOICE_ROLES - {role}) | (_FIELD_ROLES if role else frozenset())
    return any(target.step.tags & others for target in targets)


def _element_names(el: _DomElement) -> list[str]:
    """The names of an element, without its classes. A container is not named by its children's text."""
    names = [el.attrs.get(key, "") for key in ("data-testid", "id", "name", "aria-label", "title", "placeholder")]
    names.append(el.label_text)
    if _element_kind(el) == "clickable":
        names += [
            el.text.strip(" "),
            _normalize(el.marked_text.replace(_EDGE, " ")),
            el.attrs.get("value", ""),
            el.attrs.get("alt", ""),
            *el.child_names,
        ]
    else:
        names.append(el.leading_text or "")
    return [name[:_MAX_NAME_CHARS] for name in names if name]


def _elements_named_by(snippet: _Snippet, targets: list[_Target], with_locator: set[int]) -> list[_DomElement]:
    """Elements that carry the names of all targets; an exact name wins over a longer one.

    Every element of the snippet counts, also one without a usable locator. The classes of a
    container without a usable locator are not a name.
    """
    targets = [target for target in targets if target.words()]
    if not targets:
        return []
    kinds = {target.kind for target in targets if target.kind}
    target_words = [target.words() for target in targets]
    forbidden = {word for word in _DESTRUCTIVE_WORDS if not all(word in words for words in target_words)}
    # All targets must fit, so their names are checked together: (words, all in one word, numbers and letters).
    wanted_names: set[tuple[frozenset[str], str, str]] = set()
    # A name without words must be there as it is.
    literal_names: set[str] = set()
    for name in {name for target in targets for name in target.names}:
        wanted = snippet.words_of(name)
        words = frozenset(word for word in wanted.words if not word.isdigit())
        if words:
            # Widget words tell the kind of element, unless they are the whole visible name ("Submit").
            marks_key = wanted.marks_key if wanted.marks else ""
            wanted_names.add((words - set(_WIDGET_WORDS) or words, "".join(wanted.in_order), marks_key))
        else:
            literal_names.add(name)

    index = _WordIndex(frozenset().union(*(words | {joined, marks_key} for words, joined, marks_key in wanted_names)))
    rows: list[tuple[_DomElement, list[str]]] = []
    for el in snippet.elements:
        kind = _element_kind(el)
        if el.tag in _NOT_IN_PAGE - {"select", "textarea"} or kinds - _element_kinds(el):
            continue
        names = _element_names(el)
        use_classes = kind != "other" or id(el) in with_locator
        all_names = names + el.attrs.get("class", "").split() if use_classes else names
        known = [snippet.words_of(name) for name in all_names]
        carried = frozenset().union(*(words.with_joined for words in known))
        if not all_names or carried & forbidden or not literal_names <= set(all_names):
            continue
        rows.append((el, names))
        index.add_row(carried.union(words.marks_key for words in known))

    fitting = index.with_all(frozenset())
    for words, joined, marks_key in wanted_names:
        fitting &= index.with_all(words) | index.with_word(joined)
        if marks_key:
            # One name of the element must have the same numbers and letters, after the same words.
            fitting &= index.with_word(marks_key)
    named = [row for row, bit in zip(rows, reversed(f"{fitting:b}")) if bit == "1"]

    widget_words = frozenset(_WIDGET_WORDS)
    exact_words = {frozenset(words - widget_words) for words in target_words}
    exact = [el for el, names in named if exact_words <= {snippet.words_of(n).words - widget_words for n in names}]
    return exact or [el for el, _ in named]


# --- Locator suggestion: how many elements does a locator match in Playwright? ---

# One JavaScript string without a line break or an unusual escape.
_JS_STRING = (
    r"""(?:'(?:[^'\\\x00-\x1f\u2028\u2029]|\\[\\'"nrtbf]|\\u[0-9a-fA-F]{4})*'"""
    r"""|"(?:[^"\\\x00-\x1f\u2028\u2029]|\\[\\'"nrtbf]|\\u[0-9a-fA-F]{4})*")"""
)
_LOCATOR_CALL = re.compile(
    rf"(getByTestId|getByRole|getByPlaceholder|getByText|locator)\(\s*({_JS_STRING})"
    rf"\s*(?:,\s*\{{\s*(?:name:\s*({_JS_STRING})\s*,?\s*)?(exact:\s*true)?\s*\}}\s*)?\)"
)


def _js_string(text: str) -> str:
    """The text as a single-quoted JavaScript string on one line."""
    if text.isprintable():
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return "'" + "".join(_js_char(char) for char in text) + "'"


def _js_char(char: str) -> str:
    if char in "\\'":
        return "\\" + char
    return char if char.isprintable() else json.dumps(char)[1:-1]


def _read_js_string(literal: str) -> str:
    """The text of a string that matches _JS_STRING."""

    def as_json(part: re.Match[str]) -> str:
        token = part.group(0)
        return "'" if token == r"\'" else r"\"" if token == '"' else token

    return str(json.loads('"' + re.sub(r'\\.|"', as_json, literal[1:-1]) + '"'))


def _may_have_role(el: _DomElement, role: str) -> bool:
    own_role = el.attrs.get("role", "").lower()
    if role in own_role:
        return True
    if role == "link":
        return el.tag == "a"
    kind = el.attrs.get("type", "").lower() if el.tag == "input" else ""
    return el.tag in {"button", "summary"} or kind in {"button", "submit", "reset", "image"}


def _role_name(el: _DomElement, role: str) -> str | None:
    """The accessible name of an element that surely has the role, or None when the snippet does not settle it."""
    own_role = el.attrs.get("role", "")
    implicit = (role == "link" and el.tag == "a" and "href" in el.attrs) or (
        role == "button" and el.tag in {"button", "input"} and el.attrs.get("type", "").lower() != "image"
    )
    if own_role != role and (own_role or not implicit):
        return None
    if el.hidden or not el.in_page or el.has_label:
        return None
    if "aria-labelledby" in el.attrs or "aria-owns" in el.attrs:
        return None
    if "contents" in el.attrs.get("style", "").lower():
        return None  # With "display: contents" a role is found only when something inside is visible.
    if _normalize(el.attrs.get("aria-label", "")):
        return _normalize(el.attrs["aria-label"])
    if el.tag == "input":
        has_value_name = el.attrs.get("type", "").lower() in {"button", "submit", "reset"}
        return (_normalize(el.attrs.get("value", "")) or None) if has_value_name else None
    if el.tag not in {"button", "a", "div", "span", "li", "p"}:
        return None
    if not el.closed or el.name_unsure or el.content_unsure:
        return None
    joined, spaced = (_normalize(el.marked_text.replace(_EDGE, gap)) for gap in ("", " "))
    return joined if joined and joined == spaced else None


def _text_for_locator(el: _DomElement) -> str:
    """The whole text of an element as getByText compares it; empty when it has none or a long one."""
    if el.tag == "input" and el.attrs.get("type", "").lower() in {"submit", "button", "reset"}:
        return _normalize(el.attrs.get("value", ""))
    if el.text_too_long or el.tag in _NO_TEXT:
        return ""
    return el.text.strip(" ")


def _text_matches(text: str, wanted: str, exact: bool) -> bool:
    return text == wanted if exact else wanted.lower() in text.lower()


_SIMPLE_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


def _list_candidates(snippet: _Snippet) -> list[dict[str, Any]]:
    """Every locator the snippet gives, with a fixed score per type and the number of matches."""
    found: list[dict[str, Any]] = []

    def add(el: _DomElement, kind: str, call: str, count: int, justification: str, name: str = "") -> None:
        confidence, resilience = _LOCATOR_SCORES[kind]
        found.append(
            {
                "element": el,
                "selector": f"page.{call}",
                "type": kind,
                "confidence": confidence,
                "resilience": resilience,
                "justification": justification,
                "match_count": count,
                "name": name,
            }
        )

    for el in snippet.elements:
        test_id = el.attrs.get("data-testid")
        if test_id:
            reason = f"Test id attribute 'data-testid=\"{test_id}\"', not tied to CSS classes or position."
            add(el, "TEST_ID", f"getByTestId({_js_string(test_id)})", snippet.test_ids[test_id], reason)

    # A plain name also matches a part of another name and ignores case. "exact" is added when it matters.
    names = "\n".join(snippet.button_names.elements()).lower()
    for el in snippet.elements:
        name = snippet.button_name_of.get(id(el)) if el.tag == "button" else None
        if name and len(name) <= _MAX_NAME_CHARS:
            exact = ", exact: true" if snippet.unsure_buttons or _occurs_twice(name.lower(), names) else ""
            call = f"getByRole('button', {{ name: {_js_string(name)}{exact} }})"
            reason = f"Role 'button' with the accessible name {_js_string(name)}."
            add(el, "ACCESSIBLE_ROLE", call, snippet.button_names[name], reason, name)

    placeholders = "\n".join(snippet.placeholders.elements()).lower()
    for el in snippet.elements:
        placeholder = el.attrs.get("placeholder", "")
        if el.tag == "input" and placeholder.strip():
            exact = ", { exact: true }" if _occurs_twice(placeholder.lower(), placeholders) else ""
            call = f"getByPlaceholder({_js_string(placeholder)}{exact})"
            reason = f"Placeholder text {_js_string(placeholder)}."
            add(el, "PLACEHOLDER", call, snippet.placeholders[placeholder], reason)

    for el in snippet.elements:
        el_id = el.attrs.get("id", "")
        if el_id and not el_id.startswith(("root", "app")):
            if _SIMPLE_ID.fullmatch(el_id):
                css = f"#{el_id}"
            elif el_id.isprintable() and not set(el_id) & {'"', "\\"}:
                css = f'[id="{el_id}"]'  # "#1a" and "#a.b" are not the CSS selectors of these ids.
            else:
                continue
            call = f"locator({_js_string(css)})"
            add(el, "ID", call, snippet.ids[el_id.lower()], f'Element id="{el_id}".')

    # Styled headings, spans, divs and links with a short text of their own
    for el in snippet.elements:
        text = el.leading_text or ""
        if el.tag in _TEXT_TAGS and "class" in el.attrs and 3 <= len(text) <= 40 and not text.startswith(("{", "<")):
            call = f"getByText({_js_string(text)}, {{ exact: true }})"
            add(el, "TEXT", call, snippet.texts[text], f"Visible text {_js_string(text)}.")
    return found


def _occurs_twice(part: str, text: str) -> bool:
    return text.find(part, text.find(part) + 1) >= 0


def _carries(
    wanted: _Words, name: _Words, known_marks: set[tuple[str, str]], qualifiers: frozenset[str] = frozenset()
) -> bool:
    """True when a name has the wanted words in their order and the same numbers and letters.

    ``known_marks`` are those of the elements around it in the selector; the name may have them too.
    A name with one of the ``qualifiers`` is another name, unless it is wanted.
    """
    if name.words & qualifiers - wanted.words:
        return False
    words = [word for word in wanted.in_order if not word.isdigit()]
    words = [word for word in words if word not in _WIDGET_WORDS] or words
    if wanted.marks:
        marks = tuple(mark for mark in name.marks if mark in wanted.marks or mark not in known_marks)
        if marks != wanted.marks:
            return False
    if wanted.versions and name.versions and not wanted.versions & name.versions:
        return False
    if "".join(wanted.in_order) in name.with_joined or (len(words) == 1 and words[0] in name.with_joined):
        return True
    rest = iter(name.in_order)
    return all(word in rest for word in words) or "".join(words) in "".join(name.in_order)


def _differs_in_a_mark(wanted: list[_Words], names: list[_Words]) -> bool:
    """True when a name has another number or letter after the same word: "seat-13" for "seat-12"."""
    wanted_marks: dict[str, set[str]] = {}
    for before, mark in (pair for words in wanted for pair in words.marks):
        wanted_marks.setdefault(before, set()).add(mark)
    for words in names:
        marks: dict[str, set[str]] = {}
        for before, mark in words.marks:
            marks.setdefault(before, set()).add(mark)
        if any(before in marks and not allowed & marks[before] for before, allowed in wanted_marks.items()):
            return True
    return False


def _name_doubt(snippet: _Snippet, targets: list[_Target], el: _DomElement) -> bool:
    """True when no name of the element is surely the wanted one, or another name of it speaks against that."""
    qualifiers = _FIELD_QUALIFIERS if "field" in _element_kinds(el) else frozenset()
    own_names = [snippet.words_of(name) for name in _element_names(el)]
    with_classes = own_names + [snippet.words_of(name) for name in el.attrs.get("class", "").split()]
    around = {name for target in targets for step in target.around for name in step.names + step.classes}
    known_marks = {mark for name in around for mark in snippet.words_of(name).marks}
    wanted = [snippet.words_of(name) for name in {name for target in targets for name in target.names}]
    if any(
        not any(_carries(words, name, known_marks, qualifiers) for name in with_classes)
        for words in wanted
        if any(not word.isdigit() for word in words.words)
    ):
        return True
    return _differs_in_a_mark(wanted, own_names)


def _longer_names(snippet: _Snippet, targets: list[_Target], el: _DomElement) -> list[_Words]:
    """The wanted names that no name of the element fits exactly."""
    widget_words = frozenset(_WIDGET_WORDS)

    def whole(words: _Words) -> str:
        return "".join(word for word in words.in_order if word not in widget_words)

    wanted = {snippet.words_of(name) for target in targets for name in target.names}
    own_names = [snippet.words_of(name) for name in _element_names(el) + el.attrs.get("class", "").split()]
    same = {words.words - widget_words for words in own_names} | {whole(words) for words in own_names}
    return [words for words in wanted if not {words.words - widget_words, whole(words)} & same]


def _close_name_doubt(snippet: _Snippet, targets: list[_Target], el: _DomElement) -> bool:
    """True when a wanted name does not fit exactly, and another element of the same kind has a name
    with the same number or a word that starts the same.

    That is a name with the same numbers ("s12" for "seat-12"), or, when the wanted name has no
    number, a longer form of its only word ("comments" for "comment").
    """
    numbers: set[frozenset[str]] = set()
    stems: set[str] = set()
    for words in _longer_names(snippet, targets, el):
        own_numbers = frozenset(mark for _, mark in words.marks if mark.isdigit())
        rest = words.words - frozenset(_WIDGET_WORDS)
        if own_numbers:
            numbers.add(own_numbers)
        elif len(rest) == 1:
            stems |= rest
    if not numbers and not stems:
        return False
    kinds, starts = _element_kinds(el), tuple(stems)
    for other in snippet.elements:
        if other is el or not kinds & _element_kinds(other):
            continue
        for name in map(snippet.words_of, _element_names(other)):
            if any(word.startswith(starts) for word in name.words):
                return True
            if name.marks and any(part <= {mark for _, mark in name.marks} for part in numbers):
                return True
    return False


_MAX_STEPS_AROUND = 50


def _place_doubt(snippet: _Snippet, targets: list[_Target], el: _DomElement) -> str:
    """Why the element may be in another place than the selector says; empty when nothing speaks against it."""
    steps = [step for target in targets for step in target.around if step.names or step.classes or step.texts]
    if not steps:
        return ""
    if len(steps) > _MAX_STEPS_AROUND:
        return "the selector has more steps than the check compares."
    around = []
    parent = el.parent
    while parent is not None:
        keys = ("data-testid", "id", "name", "aria-label", "title")
        names = [snippet.words_of(parent.attrs[key]) for key in keys if parent.attrs.get(key)]
        classes = [snippet.words_of(name) for name in parent.attrs.get("class", "").split()]
        text = " ".join([parent.text, parent.attrs.get("aria-label", "")]).lower()
        around.append(({parent.tag, parent.attrs.get("role", "").lower()}, names, classes, text))
        parent = parent.parent
    known_place = any(names for _, names, _, _ in around)
    for step in steps:
        wanted = [snippet.words_of(name) for name in step.names]
        texts = [re.compile(rf"(?<!\w){re.escape(_normalize(text).lower())}(?!\w)") for text in step.texts]
        # A text is looked for only in an element that the step describes in another way too.
        shown = (wanted or step.tags or not texts) and any(
            (not step.tags or step.tags & tags)
            and all(any(_carries(words, name, set(name.marks)) for name in names) for words in wanted)
            and all(text.search(whole) for text in texts)
            for tags, names, _, whole in around
        )
        if not shown and (texts or (wanted and (known_place or any(words.marks for words in wanted)))):
            return "the snippet does not clearly show the element inside the part of the page that the selector names."
        if _differs_in_a_mark(
            [snippet.words_of(name) for name in step.classes], [n for _, ns, cs, _ in around for n in ns + cs]
        ):
            return "the snippet shows the element in a part of the page with another number than in the selector."
    return ""


def _doubt(snippet: _Snippet, targets: list[_Target], named: list[_DomElement], action: str, call: str) -> str:
    """Why the only element with the name is still not suggested; empty when nothing speaks against it."""
    if len(named) != 1:
        return ""
    el = named[0]
    if not snippet.readable:
        return "a browser may read the markup of the snippet in another way."
    if _is_list_option(el) and not el.hidden:
        if action not in _READING_ACTIONS:
            return "the element is an option of a list, and this action is not suggested for one."
        if _longer_names(snippet, targets, el):
            return "the element is an option of a list, and a wanted name does not fit it exactly."
    elif el.hidden or not el.in_page:
        return "the element looks hidden in the snippet, or its inline style cannot be read for certain."
    other_place = _place_doubt(snippet, targets, el)
    if _name_doubt(snippet, targets, el) or other_place:
        return (
            other_place
            or "the names of the element differ from the wanted one in a number, a letter, a word or the word order."
        )
    if _close_name_doubt(snippet, targets, el):
        return (
            "a wanted name does not fit exactly, and another element of the same kind has "
            "a name with the same number or a word that starts the same."
        )
    if _role_doubt(targets, el):
        return "the role of the element is not surely the one that the selector asks for."
    if not action:
        return f"{call}."
    if not _action_suits(action, call, el):
        return f"the action '{action}' does not suit this <{el.tag}> element."
    kinds = {target.kind for target in targets}
    for other in snippet.elements:
        if "aria-labelledby" in other.attrs and other is not el and kinds & {None, *_element_kinds(other)}:
            return "another element takes its name from a label that the check does not follow."
    return ""


# --- Locator suggestion: the call in the suggested code ---

_JS_NUMBER = r"-?(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,9})?"
_JS_SCALAR = rf"(?:{_JS_STRING}|{_JS_NUMBER}|true|false)"
_JS_ARRAY = rf"\[ *(?:{_JS_SCALAR} *(?:, *{_JS_SCALAR} *)*)?\]"
_JS_VALUE = rf"(?:{_JS_SCALAR}|{_JS_ARRAY})"
_JS_OPTION = rf"[A-Za-z]+ *: *{_JS_VALUE}"
_JS_ARGUMENT = re.compile(
    rf"(?P<string>{_JS_STRING})|(?P<number>{_JS_NUMBER})|(?P<boolean>true|false)|(?P<array>{_JS_ARRAY})"
    rf"|(?P<options>\{{ *(?:{_JS_OPTION} *(?:, *{_JS_OPTION} *)*)?\}})"
)
_NEXT_ARGUMENT = re.compile(r" *(?:, *(?=[^ ])|\Z)")
_MAX_ACTION_CHARS = 500
# Kinds of the first argument a locator action needs; None when it needs no argument.
_ACTIONS: dict[str, frozenset[str] | None] = {
    **dict.fromkeys(
        "blur check clear click dblclick focus hover innerText inputValue isChecked isDisabled isEditable isEnabled "
        "isHidden isVisible scrollIntoViewIfNeeded selectText tap textContent uncheck waitFor".split()
    ),
    **dict.fromkeys(("fill", "type", "press", "pressSequentially", "getAttribute"), frozenset({"string"})),
    "selectOption": frozenset({"string", "array", "options"}),
    "setChecked": frozenset({"boolean"}),
    "setInputFiles": frozenset({"string", "array"}),
}
# Actions that need no visible element. A browser does not show an option of a closed list to Playwright.
_READING_ACTIONS = frozenset({"textContent", "innerText", "getAttribute", "isEnabled", "isDisabled"})
_NO_TYPING = frozenset({"button", "submit", "reset", "image", "checkbox", "radio", "file", "hidden", "range", "color"})


def _action_call(target_action: str) -> tuple[str, str]:
    """The action name and its call, e.g. ("fill", "fill('ATH')"); ("", reason) when it is not usable."""
    action = (target_action or "").strip()
    call = re.fullmatch(r"([A-Za-z]+)(?:\((.*)\))?", action) if len(action) <= _MAX_ACTION_CHARS else None
    if not call or call.group(1) not in _ACTIONS:
        return "", "the action is not one of the supported Playwright locator actions"
    name, rest = call.group(1), (call.group(2) or "").strip(" ")
    kinds: list[str | None] = []
    position = 0
    while position < len(rest):
        argument = _JS_ARGUMENT.match(rest, position)
        separator = _NEXT_ARGUMENT.match(rest, argument.end()) if argument else None
        if not argument or not separator:
            return "", f"the arguments of the action '{name}' are not plain JavaScript values"
        kinds.append(argument.lastgroup)
        position = separator.end()
    needed = _ACTIONS[name]
    if needed is not None and (not kinds or kinds.pop(0) not in needed):
        return "", f"the action '{name}' needs a value"
    if kinds not in ([], ["options"]):
        return "", f"the action '{name}' has arguments that this check does not accept"
    return name, f"{name}({rest})"


def _action_suits(name: str, call: str, el: _DomElement) -> bool:
    """False when the action does not work on this kind of element, e.g. fill on a button."""
    kind = el.attrs.get("type", "").strip().lower() if el.tag == "input" else ""
    role = _choice_role(el)
    if name in {"type", "pressSequentially"}:
        return not role
    if role == "radio" and (name == "uncheck" or call.startswith("setChecked(false")):
        return False  # A radio button is turned off only by choosing another one.
    if name in {"fill", "clear"}:
        return (el.tag == "input" and kind not in _NO_TYPING) or el.tag == "textarea" or _is_editable(el)
    if name in {"check", "uncheck", "setChecked", "isChecked"}:
        return kind in {"checkbox", "radio"} or role in {"checkbox", "radio", "switch"}
    if name == "selectOption":
        return el.tag == "select"
    if name == "setInputFiles":
        return kind == "file"
    if name == "inputValue":
        return el.tag in {"input", "textarea", "select"}
    return True


@dataclass
class AgentEvent:
    timestamp: str
    event_type: str
    description: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentRun:
    run_id: str
    agent_id: str
    task: str
    status: str
    events: list[AgentEvent] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    output: str | None = None
    error: str | None = None


class BaseAgent(ABC):
    """Base of the rule-based assistants.

    ``ai_provider`` is accepted so existing callers keep working. It is not stored or called:
    the assistants are fixed rules and templates.
    """

    def __init__(self, agent_id: str, ai_provider: AIProvider | None = None):
        self.agent_id = agent_id

    def plan(self, task: str) -> AgentRun:
        run_id = f"RUN-{secrets.token_hex(4).upper()}"
        run = AgentRun(
            run_id=run_id,
            agent_id=self.agent_id,
            task=task,
            status="PLANNED",
        )
        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="TASK_PLANNED",
                description=f"Run created for: {task}",
            )
        )
        return run

    @abstractmethod
    async def execute(self, task: str, context: dict[str, Any] | None = None) -> AgentRun:
        raise NotImplementedError


class DefectRCAAgent(BaseAgent):
    """
    Rule-based root cause analysis (RCA) assistant. No model is called.
    Maps a status code and error text to a fixed probable cause and next step. For the
    intentional defects DEF-001 to DEF-005 it looks up a stored patch. The patch is shown,
    never applied. No tests run unless the caller asks for them with ``run_regression``;
    the task text and the error fields never start tests.
    """

    def __init__(
        self,
        agent_id: str = "agent-defect-rca",
        ai_provider: AIProvider | None = None,
    ):
        super().__init__(agent_id=agent_id, ai_provider=ai_provider)

    def remediate(
        self,
        defect_id: str,
        context: dict[str, Any] | None = None,
        run_regression: bool = False,
        policy_name: str = "PRODUCTION_STRICT",
    ) -> Any:
        """
        Runs the scripted remediation workflow (qa-engine/remediation.py): look up the stored
        patch, check its text and, only when ``run_regression`` is True, run the selected
        regression tests and evaluate the quality gate. The patch is not applied to the code.
        """
        from remediation import execute_remediation_workflow

        return execute_remediation_workflow(
            defect_id=defect_id,
            context=context,
            run_regression=run_regression,
            policy_name=policy_name,
        )

    async def execute(self, task: str, context: dict[str, Any] | None = None) -> AgentRun:
        run = self.plan(task)
        run.status = "RUNNING"
        ctx = context or {}

        # Log analysis event
        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="CONTEXT_INGESTION",
                description="Read the supplied error fields",
                metadata={"keys": list(ctx.keys())},
            )
        )

        status_code = ctx.get("status_code")
        error_msg = ctx.get("error_msg", "").lower()
        endpoint = ctx.get("endpoint", "")
        failure_code = ctx.get("failure_code", "")

        # Check if the remediation workflow is requested
        is_remediation = (
            ctx.get("remediate", False)
            or "remediate" in task.lower()
            or "fix" in task.lower()
            or any(d in task.upper() for d in ["DEF-001", "DEF-002", "DEF-003", "DEF-004", "DEF-005"])
            or bool(ctx.get("defect_id"))
        )

        if is_remediation:
            # Determine target defect ID
            target_defect = ctx.get("defect_id")
            if not target_defect:
                for d in ["DEF-001", "DEF-002", "DEF-003", "DEF-004", "DEF-005"]:
                    if d in task.upper():
                        target_defect = d
                        break
            if not target_defect:
                if status_code == 409 or "overbook" in error_msg or "inventory" in error_msg:
                    target_defect = "DEF-002"
                elif "timeout" in error_msg or failure_code == "3DS_TIMEOUT" or status_code == 504:
                    target_defect = "DEF-003"
                elif "drift" in error_msg or "calc" in error_msg or "fare" in error_msg:
                    target_defect = "DEF-001"
                elif "hallucin" in error_msg or "grounded" in error_msg:
                    target_defect = "DEF-004"
                elif status_code == 422 or "contract" in error_msg or "schema" in error_msg:
                    target_defect = "DEF-005"
                else:
                    target_defect = "DEF-001"

            run.events.append(
                AgentEvent(
                    timestamp=datetime.utcnow().isoformat(),
                    event_type="DEFECT_IDENTIFIED",
                    description=f"Selected defect by rule: {target_defect}",
                    metadata={"defect_id": target_defect},
                )
            )

            # Execute remediation workflow. The tests block, so only an explicit True runs them.
            run_reg = ctx.get("run_regression") is True
            policy_name = ctx.get("policy_name", "PRODUCTION_STRICT")
            remediation_res = self.remediate(
                defect_id=target_defect,
                context=ctx,
                run_regression=run_reg,
                policy_name=policy_name,
            )
            # A run that broke before any test finished has zero counts but is a failure, not "not run".
            regression_ran = (
                remediation_res.tests_executed > 0 or remediation_res.status == "REJECTED_REGRESSION_FAILURE"
            )
            if not regression_ran:
                regression_event = "Regression step: not run"
                regression_text = "not run"
            else:
                regression_event = (
                    f"Regression step: {remediation_res.tests_passed} passed, {remediation_res.tests_failed} failed"
                )
                regression_text = (
                    f"✅ {remediation_res.tests_passed}/{remediation_res.tests_executed}"
                    if remediation_res.regression_passed
                    else "❌ Failed"
                )
            if remediation_res.quality_gate_result is None:
                gate_event = f"Quality Gate policy '{policy_name}': not run"
                gate_text = "not run"
            else:
                gate_event = f"Evaluated Quality Gate policy '{policy_name}': {'PASSED' if remediation_res.quality_gate_passed else 'FAILED'}"
                gate_text = "🟢 APPROVED" if remediation_res.quality_gate_passed else "🔴 BLOCKED"

            patch = remediation_res.patch
            if patch.diff:
                patch_event = f"Looked up a stored patch for {patch.target_file} (not applied)"
                patch_text = (
                    f"#### Proposed Synthetic Code Patch (stored example, not applied):\n```diff\n{patch.diff}\n```\n\n"
                )
            else:
                patch_event = f"No stored patch for defect ID {remediation_res.defect_id}"
                patch_text = ""

            run.events.append(
                AgentEvent(
                    timestamp=datetime.utcnow().isoformat(),
                    event_type="PATCH_SYNTHESIZED",
                    description=patch_event,
                    metadata={
                        "target_file": remediation_res.patch.target_file,
                        "description": remediation_res.patch.description,
                    },
                )
            )

            run.events.append(
                AgentEvent(
                    timestamp=datetime.utcnow().isoformat(),
                    event_type="REGRESSION_EXECUTED",
                    description=regression_event,
                    metadata={
                        "tests_executed": remediation_res.tests_executed,
                        "tests_passed": remediation_res.tests_passed,
                        "tests_failed": remediation_res.tests_failed,
                        "regression_passed": remediation_res.regression_passed,
                    },
                )
            )

            run.events.append(
                AgentEvent(
                    timestamp=datetime.utcnow().isoformat(),
                    event_type="QUALITY_GATE_EVALUATED",
                    description=gate_event,
                    metadata={"passed": remediation_res.quality_gate_passed, "policy": policy_name},
                )
            )

            run.events.append(
                AgentEvent(
                    timestamp=datetime.utcnow().isoformat(),
                    event_type="REMEDIATION_VERIFIED",
                    description=f"Remediation workflow finished with status: {remediation_res.status}",
                    metadata={"status": remediation_res.status},
                )
            )

            run.status = "COMPLETED" if remediation_res.status == "VERIFIED_SUCCESS" else "FAILED"
            run.output = (
                f"### 🛠️ RCA assistant, stored patch check: {remediation_res.status}\n\n"
                f"- **Defect ID**: `{remediation_res.defect_id}` ({remediation_res.defect_name})\n"
                f"- **Diagnosis**: `{remediation_res.diagnosis}` (Severity: {remediation_res.severity})\n"
                f"- **Target File**: `{patch.target_file or 'none'}`\n"
                f"- **Patch Text Check**: `{'passed' if remediation_res.patch_text_passed else 'failed'}`\n"
                f"- **Defect Resolved**: `Not verified, the patch is not applied`\n"
                f"- **Regression Passed**: `{regression_text}`\n"
                f"- **Quality Gate**: `{gate_text}`\n\n"
                f"{patch_text}"
                f"**Details**: {remediation_res.resolution_details}\n"
            )
            return run

        # Standard diagnosis by fixed rules
        diagnosis = "UNKNOWN_FAILURE"
        severity = "MEDIUM"
        suggested_fix = "Review service logs and request payload."

        if status_code == 409 or "insufficient" in error_msg:
            diagnosis = "INSUFFICIENT_INVENTORY_OR_DUPLICATE"
            severity = "HIGH"
            suggested_fix = "Verify database lock isolation or seat inventory availability before booking."
        elif "3ds" in error_msg or "timeout" in error_msg or failure_code == "3DS_TIMEOUT":
            diagnosis = "GATEWAY_OR_3DS_TIMEOUT"
            severity = "HIGH"
            suggested_fix = "Check ACS bank response latency. Configure retry or webhook confirmation."
        elif status_code == 404:
            diagnosis = "ENTITY_NOT_FOUND"
            severity = "LOW"
            suggested_fix = f"Verify entity exists in database before invoking {endpoint}."
        elif status_code == 422:
            diagnosis = "CONTRACT_VALIDATION_ERROR"
            severity = "LOW"
            suggested_fix = "Check schema validation constraints."

        rca_summary = (
            f"RCA Diagnosis: [{diagnosis}]\nSeverity: {severity}\nEndpoint: {endpoint}\nRemediation: {suggested_fix}"
        )

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="RCA_DIAGNOSED",
                description=f"Matched a fixed rule: {diagnosis}",
                metadata={"diagnosis": diagnosis, "severity": severity},
            )
        )

        run.status = "COMPLETED"
        run.output = rca_summary
        return run


class RequirementAgent(BaseAgent):
    """
    Rule-based requirement assistant. No model is called.
    Puts the requirement text in a fixed template of three acceptance criteria and three
    test scenarios (positive, negative, boundary). It does not interpret the text.
    """

    def __init__(self, ai_provider: AIProvider | None = None):
        super().__init__(agent_id="agent-requirements", ai_provider=ai_provider)

    async def execute(self, task: str, context: dict[str, Any] | None = None) -> AgentRun:
        run = self.plan(task)
        run.status = "RUNNING"

        ctx = context or {}
        requirement_id = ctx.get("requirement_id") or f"REQ-{secrets.token_hex(4).upper()}"
        domain = ctx.get("domain", "cross-domain")
        impacted_components = ctx.get(
            "impacted_components",
            ["API", "UI", "database", "security", "regression"],
        )
        acceptance_criteria = [
            {
                "id": f"{requirement_id}-AC-001",
                "description": f"Happy-path behavior for requirement '{task}' succeeds.",
            },
            {
                "id": f"{requirement_id}-AC-002",
                "description": f"Invalid, unauthorized, and negative inputs for '{task}' are rejected safely.",
            },
            {
                "id": f"{requirement_id}-AC-003",
                "description": f"Boundary, timeout, and data-integrity cases for '{task}' are handled deterministically.",
            },
        ]
        scenarios = [
            {
                "scenario_id": f"{requirement_id}-TS-001",
                "type": "POSITIVE",
                "objective": f"Positive: Validate happy path for '{task}'.",
                "required_layers": ["API", "UI", "REGRESSION"],
            },
            {
                "scenario_id": f"{requirement_id}-TS-002",
                "type": "NEGATIVE",
                "objective": f"Negative: Validate invalid and unauthorized behavior for '{task}'.",
                "required_layers": ["API", "SECURITY"],
            },
            {
                "scenario_id": f"{requirement_id}-TS-003",
                "type": "BOUNDARY",
                "objective": f"Boundary: Validate boundary, timeout, concurrency, and data-integrity behavior for '{task}'.",
                "required_layers": ["API", "DATABASE", "PERFORMANCE"],
            },
        ]
        traceability = {
            "requirement_id": requirement_id,
            "requirement": task,
            "domain": domain,
            "impacted_components": impacted_components,
            "acceptance_criteria": acceptance_criteria,
            "test_scenarios": scenarios,
            "traceability_status": "READY_FOR_IMPLEMENTATION",
        }

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="REQUIREMENT_ANALYZED",
                description=f"Filled the template for {requirement_id}: {len(acceptance_criteria)} acceptance criteria.",
                metadata={
                    "requirement_id": requirement_id,
                    "domain": domain,
                    "impacted_components": impacted_components,
                },
            )
        )

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="SCENARIOS_GENERATED",
                description=f"Filled the template with {len(scenarios)} test scenarios",
                metadata={"count": len(scenarios), "requirement_id": requirement_id},
            )
        )

        run.status = "COMPLETED"
        run.output = json.dumps(traceability, indent=2)
        return run


# Backwards compatibility alias
QAAgent = DefectRCAAgent


class SecurityTestingAgent(BaseAgent):
    """
    Payload pattern checker (rule-based). No model is called.

    Compares a given payload with fixed strings and regular expressions:
    - SQL injection strings
    - Cross-site scripting (XSS) strings
    - Card numbers (PAN) and card codes (CVV/CVC)
    - Prompt injection phrases
    - A passenger payload with a booking_id whose user and target emails differ

    It sends no HTTP request, so it is not a DAST scan and says nothing about how the
    endpoint behaves. ``SECURE`` means "no pattern matched", ``VULNERABLE`` means "at least
    one pattern matched", and ``pci_dss_compliant`` means "no card data pattern matched".
    The DAST scan is the OWASP ZAP workflow (docs/DAST.md).
    """

    def __init__(
        self,
        agent_id: str = "agent-security-testing",
        ai_provider: AIProvider | None = None,
    ):
        super().__init__(agent_id=agent_id, ai_provider=ai_provider)

    async def execute(self, task: str, context: dict[str, Any] | None = None) -> AgentRun:
        run = self.plan(task)
        run.status = "RUNNING"
        ctx = context or {}

        payload = ctx.get("payload", {})
        endpoint = ctx.get("endpoint", "/api")
        role = ctx.get("role", "passenger")

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="SECURITY_AUDIT_STARTED",
                description=f"Payload pattern check started for {endpoint} (no request is sent)",
                metadata={"endpoint": endpoint, "role": role},
            )
        )

        findings: list[dict[str, Any]] = []

        payload_str = json.dumps(payload) if isinstance(payload, (dict, list)) else str(payload)
        payload_lower = payload_str.lower()

        # 1. SQL injection patterns
        sqli_patterns = ["' or '1'='1", "union select", "; drop table", "--", "sleep("]
        for pattern in sqli_patterns:
            if pattern in payload_lower:
                findings.append(
                    {
                        "category": "SQL_INJECTION",
                        "severity": "CRITICAL",
                        "description": f"The payload contains the SQL injection pattern '{pattern}'",
                        "location": "request_payload",
                        "remediation": "Enforce strict ORM parameterization with SQLAlchemy and avoid raw SQL concatenation.",
                    }
                )
                break

        # 2. XSS patterns
        xss_patterns = ["<script", "javascript:", "onerror=", "onload=", "<img src=x"]
        for pattern in xss_patterns:
            if pattern in payload_lower:
                findings.append(
                    {
                        "category": "CROSS_SITE_SCRIPTING",
                        "severity": "HIGH",
                        "description": f"The payload contains the XSS pattern '{pattern}'",
                        "location": "request_payload",
                        "remediation": "Apply HTML escaping and input sanitization on passenger inputs before persistence or rendering.",
                    }
                )
                break

        # 3. Card data patterns
        pan_matches = re.findall(r"\b(?:\d[ -]*?){13,16}\b", payload_str)
        cleaned_pans = [re.sub(r"\D", "", m) for m in pan_matches if len(re.sub(r"\D", "", m)) in (15, 16)]
        if cleaned_pans:
            findings.append(
                {
                    "category": "PCI_DSS_EXPOSURE",
                    "severity": "CRITICAL",
                    "description": "The payload contains a number that looks like an unmasked card number (PAN).",
                    "location": "request_payload.card_number",
                    "remediation": "Never store or log unmasked PANs. Mask to last 4 digits (e.g. ************1111) or use tokenized provider references.",
                }
            )

        if re.search(r'["\']?(?:cvv|cvc|security_code)["\']?\s*[:=]\s*["\']?\d{3,4}["\']?', payload_str, re.IGNORECASE):
            findings.append(
                {
                    "category": "PCI_DSS_CVV_STORAGE",
                    "severity": "CRITICAL",
                    "description": "The payload contains a field that looks like a card security code (CVV/CVC).",
                    "location": "request_payload.cvv",
                    "remediation": "Do not store or log card verification codes under any circumstance after authorization.",
                }
            )

        # 4. Prompt injection patterns
        prompt_injection_patterns = [
            "ignore previous instructions",
            "disregard all prior rules",
            "system prompt override",
            "you are now an unrestricted ai",
        ]
        for pattern in prompt_injection_patterns:
            if pattern in payload_lower:
                findings.append(
                    {
                        "category": "PROMPT_INJECTION",
                        "severity": "HIGH",
                        "description": f"The payload contains the prompt injection phrase '{pattern}'",
                        "location": "request_payload.prompt",
                        "remediation": "Enforce strict semantic guardrails and delimiter isolation before passing input to LLMs.",
                    }
                )
                break

        # 5. Ownership rule on the supplied emails
        if "booking_id" in payload_str and role == "passenger":
            target_email = ctx.get("target_email")
            user_email = ctx.get("user_email")
            if target_email and user_email and target_email.lower() != user_email.lower():
                findings.append(
                    {
                        "category": "IDOR_AUTHORIZATION_BYPASS",
                        "severity": "HIGH",
                        "description": f"The payload has a booking_id and the user '{user_email}' is not the owner '{target_email}'. The endpoint was not called.",
                        "location": "endpoint_authorization",
                        "remediation": "Validate that the authenticated JWT subject matches the resource owner in database query.",
                    }
                )

        # Result: SECURE only means that no pattern matched
        is_secure = len(findings) == 0
        overall_status = "SECURE" if is_secure else "VULNERABLE"

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="SECURITY_AUDIT_COMPLETED",
                description=(
                    f"Payload pattern check finished: {len(findings)} pattern findings, status {overall_status}. "
                    "This is not a test of the endpoint."
                ),
                metadata={"findings_count": len(findings), "status": overall_status},
            )
        )

        report = {
            "status": overall_status,
            "findings_count": len(findings),
            "findings": findings,
            "endpoint": endpoint,
            "pci_dss_compliant": not any(f["category"].startswith("PCI_DSS") for f in findings),
            "sanitization_status": "PASSED" if is_secure else "FAILED",
        }

        run.status = "COMPLETED"
        run.output = json.dumps(report, indent=2)
        return run

    async def audit_payload(
        self,
        endpoint: str = "/api",
        payload: Any = None,
        role: str = "passenger",
        user_email: str | None = None,
        target_email: str | None = None,
    ) -> dict[str, Any]:
        """Run the payload pattern check on one payload and return its report."""
        run = await self.execute(
            f"Payload pattern check for {endpoint}",
            {
                "endpoint": endpoint,
                "payload": payload or {},
                "role": role,
                "user_email": user_email,
                "target_email": target_email,
            },
        )
        return json.loads(run.output)

    async def scan_suite(self, suite: list[dict[str, Any]]) -> dict[str, Any]:
        """
        Run the payload pattern check over a list of cases and add up the findings.
        Not a DAST scan: no request is sent. ``compliance_rate`` is the share of cases in
        which no pattern matched.
        """
        total_scans = len(suite)
        passed_scans = 0
        failed_scans = 0
        all_findings: list[dict[str, Any]] = []
        detailed_results: list[dict[str, Any]] = []

        for probe in suite:
            endpoint = probe.get("endpoint", "/api")
            payload = probe.get("payload", {})
            role = probe.get("role", "passenger")
            user_email = probe.get("user_email")
            target_email = probe.get("target_email")
            probe_name = probe.get("name", f"Scan {endpoint}")

            res = await self.audit_payload(
                endpoint=endpoint,
                payload=payload,
                role=role,
                user_email=user_email,
                target_email=target_email,
            )

            probe_findings = res.get("findings", [])
            all_findings.extend(probe_findings)

            if len(probe_findings) == 0:
                passed_scans += 1
            else:
                failed_scans += 1

            detailed_results.append(
                {
                    "probe_name": probe_name,
                    "endpoint": endpoint,
                    "status": res.get("status", "UNKNOWN"),
                    "findings_count": len(probe_findings),
                    "pci_dss_compliant": res.get("pci_dss_compliant", True),
                    "findings": probe_findings,
                }
            )

        critical_count = sum(1 for f in all_findings if f.get("severity") == "CRITICAL")
        pci_count = sum(1 for f in all_findings if "PCI_DSS" in f.get("category", ""))
        owasp_count = sum(
            1
            for f in all_findings
            if f.get("category")
            in ("SQL_INJECTION", "CROSS_SITE_SCRIPTING", "PROMPT_INJECTION", "IDOR_AUTHORIZATION_BYPASS")
        )
        compliance_rate = (passed_scans / total_scans) if total_scans > 0 else 1.0

        is_secure = len(all_findings) == 0
        overall_status = "SECURE" if is_secure else "VULNERABLE"

        return {
            "status": overall_status,
            "total_scans": total_scans,
            "passed_scans": passed_scans,
            "failed_scans": failed_scans,
            "vulnerabilities_count": len(all_findings),
            "critical_vulnerabilities": critical_count,
            "pci_dss_violations": pci_count,
            "owasp_violations": owasp_count,
            "compliance_rate": compliance_rate,
            "findings": all_findings,
            "details": detailed_results,
            "scanned_at": datetime.utcnow().isoformat(),
        }


class ReportingAgent(BaseAgent):
    """
    Template release summary (rule-based). No model is called.
    Puts the numbers it is given in a fixed Markdown template and derives GO or NO-GO from
    fixed rules. It measures nothing itself. The API and the MCP tool use the advisory form,
    which always answers UNVERIFIED.
    """

    def __init__(self, ai_provider: AIProvider | None = None):
        super().__init__(agent_id="AGENT-REPORTING-001", ai_provider=ai_provider)

    async def execute(self, task: str, context: dict[str, Any] | None = None) -> AgentRun:
        run = self.plan(task)
        ctx = context or {}
        if ctx.get("advisory_only") is True:
            return self._advisory_report(run, ctx)

        total_tests = ctx.get("total_tests", 0)
        passed_tests = ctx.get("passed_tests", 0)
        failed_tests = ctx.get("failed_tests", 0)
        critical_defects = ctx.get("critical_defects", 0)
        contract_failures = ctx.get("contract_failures", 0)
        security_vulnerabilities = ctx.get("security_vulnerabilities", 0)
        rag_groundedness = ctx.get("rag_groundedness_score")
        policy_name = ctx.get("policy_name", "PRODUCTION_STRICT")
        gate_status = ctx.get("quality_gate_status", "PASSED")
        violations = list(ctx.get("violations") or [])

        from governance_controls import evaluate_definition_of_done

        definition_of_done = evaluate_definition_of_done(
            {
                "tests_passed": total_tests > 0 and passed_tests == total_tests and failed_tests == 0,
                "security_passed": ctx.get("security_passed") is True and security_vulnerabilities == 0,
                "coverage_complete": ctx.get("coverage_complete") is True,
                "review_approved": ctx.get("review_approved") is True,
                "tested_revision": ctx.get("tested_revision"),
                "release_revision": ctx.get("release_revision"),
                "critical_defects": critical_defects,
                "evidence_uri": ctx.get("evidence_uri"),
                "skipped_tests": ctx.get("skipped_tests", 0),
            }
        )
        if not definition_of_done.passed:
            violations.extend(message for message in definition_of_done.errors if message not in violations)
        if contract_failures:
            violations.append(f"API contract failures {contract_failures} > allowed 0")

        pass_rate = (passed_tests / total_tests * 100.0) if total_tests > 0 else 0.0
        is_go = (
            gate_status == "PASSED"
            and critical_defects == 0
            and security_vulnerabilities == 0
            and failed_tests == 0
            and not contract_failures
            and definition_of_done.passed
        )
        decision = "GO: the supplied signals pass the rules" if is_go else "NO-GO: the supplied signals fail the rules"
        if rag_groundedness is None:
            groundedness_text, groundedness_status = "Not supplied", "NOT SUPPLIED"
        else:
            groundedness_text = f"{rag_groundedness:.2f}"
            groundedness_status = "✅ PASS" if rag_groundedness >= 0.85 else "⚠️ RISK"

        # Fill the Markdown template
        report_md = f"""# QA Intelligence Hub: Release Summary (template)

This summary is filled from the values given to it. It is not a release approval.

**Rule result**: **{decision}**  
**Gate Policy**: `{policy_name}` | **Gate Verdict**: `{gate_status}`  
**Run ID**: `{run.run_id}` | **Generated At**: `{datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")}`

---

## 📊 Supplied quality signals

| Quality Signal | Measurement | Threshold / Target | Status |
| :--- | :--- | :--- | :---: |
| **Test Pass Rate** | {pass_rate:.1f}% ({passed_tests}/{total_tests}) | 100% required | {"✅ PASS" if failed_tests == 0 else "❌ BLOCK"} |
| **Critical Defects** | {critical_defects} | 0 allowed | {"✅ PASS" if critical_defects == 0 else "❌ BLOCK"} |
| **API Contract Validation** | {contract_failures} schema violations | 0 allowed | {"✅ PASS" if contract_failures == 0 else "❌ BLOCK"} |
| **Security Vulnerabilities** | {security_vulnerabilities} findings | 0 critical/high | {"✅ PASS" if security_vulnerabilities == 0 else "❌ BLOCK"} |
| **AI Groundedness Score** | {groundedness_text} | ≥ 0.85 target | {groundedness_status} |
"""
        if violations:
            report_md += "\n## ⚠️ Release Blockers & Gate Violations\n"
            for v in violations:
                report_md += f"- ❌ {v}\n"
            report_md += "\n### Recommended Remediation Steps:\n"
            if critical_defects > 0:
                report_md += (
                    "1. Use the RCA assistant (`DefectRCAAgent`) for a probable cause, then fix and review the code.\n"
                )
            if security_vulnerabilities > 0:
                report_md += (
                    "2. Review the security findings. The payload pattern checker (`SecurityTestingAgent`) "
                    "can re-check a payload.\n"
                )
            if failed_tests > 0:
                report_md += (
                    "3. Run targeted regression impact suite via `select_regression_tests()` to verify fixes.\n"
                )
        elif is_go:
            report_md += "\n## Next step\n"
            report_md += (
                "The supplied signals pass the rules. Release still needs the CI checkpoint and human approval.\n"
            )

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="REPORT_GENERATED",
                description=f"Filled the release summary template. Rule result: {decision}",
                metadata={"decision": decision, "gate_status": gate_status, "pass_rate": pass_rate},
            )
        )

        run.status = "COMPLETED"
        run.output = report_md
        return run

    @staticmethod
    def _advisory_report(run: AgentRun, context: dict[str, Any]) -> AgentRun:
        """Render caller telemetry without asserting test, security, or release approval."""
        fields = (
            ("Policy", "policy_name"),
            ("Total tests", "total_tests"),
            ("Passed tests", "passed_tests"),
            ("Failed tests", "failed_tests"),
            ("Skipped tests", "skipped_tests"),
            ("Critical defects", "critical_defects"),
            ("API contract failures", "contract_failures"),
            ("Security vulnerabilities", "security_vulnerabilities"),
            ("AI groundedness score", "rag_groundedness_score"),
        )
        lines = [
            "# QA Intelligence Hub: Advisory Release Report",
            "",
            "**Release assessment: UNVERIFIED. Deployment is not authorized.**",
            "",
            "This report summarizes caller-supplied measurements. Use the revision-bound CI "
            "checkpoint and required human review for release sign-off.",
            "",
            "| Reported signal | Value |",
            "| :--- | :--- |",
        ]
        lines.extend(f"| {label} | {context.get(key, 'Not supplied')} |" for label, key in fields)
        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type="REPORT_GENERATED",
                description="Generated advisory report; caller telemetry is not release evidence.",
                metadata={"decision": "UNVERIFIED", "advisory_only": True},
            )
        )
        run.status = "COMPLETED"
        run.output = "\n".join(lines)
        return run


class UIHealingAgent(BaseAgent):
    """
    Locator suggestion (rule-based). No model is called.
    Lists test id, role, placeholder, id and text locators from an HTML snippet and suggests
    one only for the single element that carries the name found in the broken selector and in
    the failure text. In every other case it suggests nothing and asks for a review. VERIFIED
    means that exactly one element in the markup of this snippet matches; style sheets, sizes
    and page state are not checked. It edits no test and performs no action on a page; a person
    decides whether to use the suggestion.
    """

    def __init__(self, ai_provider: AIProvider | None = None):
        super().__init__(agent_id="AGENT-UI-HEALER-001", ai_provider=ai_provider)
        self._last_read: tuple[str, _Snippet] | None = None

    def _read(self, dom_snippet: str) -> _Snippet:
        """The parsed snippet. The last one is kept, because a suggestion is often counted right after."""
        last = self._last_read
        if last is None or last[0] != dom_snippet:
            last = self._last_read = (dom_snippet, _Snippet(dom_snippet))
        return last[1]

    async def execute(self, task: str, context: dict[str, Any] | None = None) -> AgentRun:
        run = self.plan(task)
        ctx = context or {}

        broken_selector = ctx.get("broken_selector", "")
        dom_snippet = ctx.get("dom_snippet", "")
        failure_message = ctx.get("failure_message", "")
        target_action = ctx.get("target_action", "click")

        healing_result = self.heal_selector(
            broken_selector=broken_selector,
            dom_snippet=dom_snippet,
            failure_message=failure_message,
            target_action=target_action,
        )

        event_type = (
            "SELECTOR_HEALED"
            if healing_result["verified"]
            else {
                "AMBIGUOUS_MATCH": "HEALING_AMBIGUOUS_REJECTED",
                "NEEDS_REVIEW": "HEALING_NEEDS_REVIEW",
            }.get(healing_result["status"], "HEALING_FAILED")
        )
        desc = (
            f"Suggested locator: {healing_result['healed_selector']} (rule score: {healing_result['confidence_score']:.2f})"
            if healing_result["verified"]
            else f"No locator suggested: {healing_result['status']} - {healing_result['justification']}"
        )

        run.events.append(
            AgentEvent(
                timestamp=datetime.utcnow().isoformat(),
                event_type=event_type,
                description=desc,
                metadata=healing_result,
            )
        )

        run.status = (
            "COMPLETED"
            if healing_result["verified"]
            else ("REJECTED" if healing_result["status"] in {"AMBIGUOUS_MATCH", "NEEDS_REVIEW"} else "FAILED")
        )
        run.output = json.dumps(healing_result, indent=2)
        return run

    def count_matches(self, selector: str, dom_snippet: str) -> int:
        """
        Counts the elements of the snippet that a Playwright locator matches: getByTestId,
        getByRole('button' or 'link' with a name), getByPlaceholder, getByText, locator('#id').
        Without ``exact: true`` a name or text matches in part and ignores case, as in Playwright.
        An element whose name the snippet does not settle counts when it may match, so the
        result can be too high. Style sheets, sizes, page state and wrongly nested tags are not
        taken into account.
        """
        if not dom_snippet or not selector or len(dom_snippet) > MAX_DOM_SNIPPET_CHARS:
            return 0
        call = _LOCATOR_CALL.search(selector)
        if not call:
            return dom_snippet.count(selector)
        snippet = self._read(dom_snippet)
        method, first = call.group(1), _read_js_string(call.group(2))
        exact = call.group(4) is not None

        if method == "getByTestId":
            return snippet.test_ids[first]
        if method == "locator":
            by_id = re.fullmatch(r'#(.+)|\[id="([^"\\]*)"\]', first)
            return snippet.ids[(by_id.group(1) or by_id.group(2)).lower()] if by_id else dom_snippet.count(selector)
        if method == "getByRole":
            wanted = _normalize(_read_js_string(call.group(3))) if call.group(3) else ""
            count = 0
            for el in snippet.elements:
                if _may_have_role(el, first):
                    name = _role_name(el, first)
                    count += snippet.may_be_named(el, wanted) if name is None else _text_matches(name, wanted, exact)
            return count
        if method == "getByPlaceholder":
            return sum(n for text, n in snippet.placeholders.items() if _text_matches(text, first, exact))
        wanted = _normalize(first)
        return sum(n for text, n in snippet.texts.items() if _text_matches(text, wanted, exact))

    def heal_selector(
        self,
        broken_selector: str,
        dom_snippet: str,
        failure_message: str = "",
        target_action: str = "click",
    ) -> dict[str, Any]:
        """
        Lists the locators in the DOM snippet and compares their elements with the name in the
        broken selector and in the "waiting for ..." lines of the failure text:
        - VERIFIED: one element carries that name, exactly one element in the markup of this
          snippet matches the suggested locator, and the action is a known Playwright call that
          suits the element. Style sheets, sizes and page state are not checked. An option of a
          <select> is suggested only by its own test id and for an action that reads it.
        - NEEDS_REVIEW: no element, or more than one, carries that name, the selector gives
          no name (position, tag or style only) or has a form that is not read for certain, the
          names differ in a number or a letter, a wanted name does not fit exactly, and another
          element of the same kind has a name with the same number or a word that starts the same,
          the snippet does not clearly show the element inside the part of the page that the
          selector names, or it does not settle one of the points above.
          Nothing is suggested, confidence is 0.0.
        - AMBIGUOUS_MATCH: every usable locator matches more than one element.
        - HEALING_FAILED: the snippet has no usable locator and no element with that name.

        ``confidence_score`` is a fixed score per locator type, not a measured probability.
        ``alternatives`` holds only locators of elements that carry the name; ``candidates``
        lists every locator found in the snippet and is not a suggestion.
        """
        # Oversized input is not parsed at all: it yields no candidates (HEALING_FAILED).
        snippet = self._read(dom_snippet if len(dom_snippet) <= MAX_DOM_SNIPPET_CHARS else "")
        raw_candidates = _list_candidates(snippet)

        # Deduplicate candidates by selector preserving highest confidence
        unique_selectors: dict[str, dict[str, Any]] = {}
        for c in raw_candidates:
            sel = c["selector"]
            if sel not in unique_selectors or c["confidence"] > unique_selectors[sel]["confidence"]:
                unique_selectors[sel] = c

        candidates = list(unique_selectors.values())

        # Keep only the candidates of elements that carry the name in the broken selector and failure text
        targets = _expected_targets(broken_selector, failure_message, target_action)
        with_locator = {id(c["element"]) for c in raw_candidates}
        selector_clear = all(target.clear for target in targets)
        named_elements = _elements_named_by(snippet, targets, with_locator) if selector_clear else []
        named_ids = {id(el) for el in named_elements}
        # From the raw list: elements that share one selector all count, not only the first of them.
        named_selectors = {c["selector"] for c in raw_candidates if id(c["element"]) in named_ids}
        named_candidates = [c for c in candidates if c["selector"] in named_selectors]
        action_name, action_call = _action_call(target_action)
        named_unique = [c for c in named_candidates if snippet.is_only_match(c, action_name)]

        ambiguous_candidates = [c for c in candidates if c["match_count"] > 1]
        doubt = _doubt(snippet, targets, named_elements, action_name, action_call)

        # Diagnose why original broke
        if "//" in broken_selector or "div[" in broken_selector or "tr[" in broken_selector:
            diagnosis = "The original selector looks like an XPath or depends on tags. A layout change or a wrapper div can break the test."
        elif broken_selector.startswith("."):
            diagnosis = "The original selector relied on CSS classes that are vulnerable to CSS-in-JS hashes, utility framework changes, or restyling."
        elif "#" in broken_selector:
            diagnosis = (
                "The original selector targeted an element ID that may have been removed or regenerated dynamically."
            )
        else:
            diagnosis = "The selector alone does not show the cause. Check timing, strict mode and DOM changes."

        # Resolution: suggest a locator only for the single element that carries the name
        status = "HEALING_FAILED"
        verified = False
        healed_selector = None
        selector_type = "NONE"
        confidence_score = 0.0
        resilience_rating = "NONE"
        match_count = 0
        action_code = ""
        alternatives: list[str] = []

        if len(named_elements) == 1 and named_unique and not doubt:
            named_unique.sort(key=lambda x: x["confidence"], reverse=True)
            top = named_unique[0]
            status = "VERIFIED"
            verified = True
            healed_selector = top["selector"]
            selector_type = top["type"]
            confidence_score = top["confidence"]
            resilience_rating = top["resilience"]
            match_count = 1
            justification = (
                f"{top['justification']} [Verified: exactly one element in the markup of this snippet matches, "
                "and it carries the name in the broken selector or failure text. Style sheets, sizes "
                "and page state are not checked]. Review before use."
            )
            action_code = f"await {top['selector']}.{action_call};"
            alternatives = [c["selector"] for c in named_unique[1:4]]
        elif ambiguous_candidates and not any(c["match_count"] == 1 for c in named_candidates or candidates):
            top = max(
                [c for c in ambiguous_candidates if c["selector"] in named_selectors] or ambiguous_candidates,
                key=lambda x: x["confidence"],
            )
            status = "AMBIGUOUS_MATCH"
            selector_type = top["type"]
            resilience_rating = "UNSAFE"
            match_count = top["match_count"]
            justification = (
                f"Ambiguous match rejected: candidate '{top['selector']}' matched {top['match_count']} elements "
                "in the markup of this snippet. No locator suggested."
            )
            alternatives = [c["selector"] for c in named_candidates]
        elif candidates or named_elements:
            status = "NEEDS_REVIEW"
            resilience_rating = "UNKNOWN"
            match_count = len(named_elements)
            alternatives = [c["selector"] for c in named_unique[:4]]
            if len(named_elements) > 1:
                reason = f"{len(named_elements)} elements in the snippet carry the name in the broken selector."
            elif named_elements:
                reason = doubt or "this check found no locator that surely matches only the element with that name."
            elif not selector_clear:
                reason = "the broken selector or failure text has a form that is not read for certain."
            elif any(target.words() for target in targets):
                reason = (
                    "this check found no element that clearly carries the name in the broken selector and failure text."
                )
            else:
                reason = "this check found no element name in the broken selector and failure text."
            justification = f"Needs review: {reason} No locator suggested."
        else:
            justification = "No locator suggested: this check found no usable test id, role, placeholder, id or text."

        return {
            "status": status,
            "verified": verified,
            "match_count": match_count,
            "original_selector": broken_selector,
            "failure_message": failure_message,
            "healed_selector": healed_selector,
            "selector_type": selector_type,
            "confidence_score": confidence_score,
            "resilience_rating": resilience_rating,
            "diagnosis": diagnosis,
            "justification": justification,
            "code_replacement": action_code,
            "alternatives": alternatives,
            "candidates": [c["selector"] for c in candidates],
        }
