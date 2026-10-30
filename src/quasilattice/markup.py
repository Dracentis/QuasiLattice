from __future__ import annotations

import copy
import html
import logging
import sqlite3
import typing

import markdown_it
import nh3

import quasilattice
import quasilattice.database

MARKDOWN_FLAVORS = ["commonmark", "gfm"]

ALLOWED_HTML_TAGS = nh3.ALLOWED_TAGS | {
    "table",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "video",
    "audio",
    "source",
    "track",
    "picture",
    "input",
}

ALLOWED_HTML_ATTRIBUTES = copy.deepcopy(nh3.ALLOWED_ATTRIBUTES)
ALLOWED_HTML_ATTRIBUTES.setdefault("*", set()).update(
    {"class", "id", "style", "title", "lang", "dir"}
)
ALLOWED_HTML_ATTRIBUTES["a"].update({"target"})
ALLOWED_HTML_ATTRIBUTES["img"].update({"srcset", "sizes", "loading", "decoding"})
ALLOWED_HTML_ATTRIBUTES["video"] = {"src", "controls", "poster", "width", "height", "preload"}
ALLOWED_HTML_ATTRIBUTES["audio"] = {"src", "controls", "preload"}
ALLOWED_HTML_ATTRIBUTES["source"] = {"src", "type", "srcset", "media"}
ALLOWED_HTML_ATTRIBUTES["track"] = {"src", "kind", "srclang", "label"}
ALLOWED_HTML_ATTRIBUTES["input"] = {"type", "checked", "disabled"}

ALLOWED_HTML_STYLE_PROPERTIES = {
    "color",
    "background-color",
    "font-family",
    "font-size",
    "font-weight",
    "font-style",
    "text-decoration",
    "text-align",
    "line-height",
    "letter-spacing",
    "filter",
    "margin",
    "margin-top",
    "margin-right",
    "margin-bottom",
    "margin-left",
    "padding",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "border",
    "border-width",
    "border-style",
    "border-color",
    "border-radius",
    "width",
    "max-width",
    "min-width",
    "height",
    "max-height",
    "min-height",
    "vertical-align",
    "white-space",
    "word-break",
    "overflow-wrap",
    "list-style",
    "list-style-type",
}

logger = logging.getLogger("quasilattice")

html_cleaner = nh3.Cleaner(
    tags=ALLOWED_HTML_TAGS,
    attributes=ALLOWED_HTML_ATTRIBUTES,
    filter_style_properties=ALLOWED_HTML_STYLE_PROPERTIES,
    url_schemes=nh3.ALLOWED_URL_SCHEMES,
    link_rel="noopener noreferrer nofollow",
    strip_comments=False,
)


def render_entry(cursor: sqlite3.Cursor, entry_dict: dict, target_markup: str = "html"):
    if target_markup.lower() == "html":
        return render_entry_to_html(cursor, entry_dict)
    return quasilattice.database.calculate_canonical_entry_bytes_from_dict(
        entry_dict
    ).decode("utf-8")


def render_entry_to_html(cursor: sqlite3.Cursor, entry_dict) -> str:
    if "content" not in entry_dict or not isinstance(entry_dict["content"], str):
        return html_cleaner.clean(
            quasilattice.database.calculate_canonical_entry_bytes_from_dict(
                entry_dict
            ).decode("utf-8")
        )

    # plain text
    if (
        "markup_language" not in entry_dict
        or not isinstance(entry_dict["markup_language"], str)
        or entry_dict["markup_language"].lower() == "plain"
        or entry_dict["markup_language"].lower() == "text"
        or entry_dict["markup_language"].lower() == "txt"
        or entry_dict["markup_language"].lower() == ""
    ):
        return html.escape(entry_dict["content"])

    # html
    if entry_dict["markup_language"].lower() == "html":
        return html_cleaner.clean(entry_dict["content"])

    # markdown
    if (
        entry_dict["markup_language"].lower() == "markdown"
        or entry_dict["markup_language"].lower() == "md"
        or entry_dict["markup_language"].lower() in MARKDOWN_FLAVORS
        or "github" in entry_dict["markup_language"].lower()
    ):
        return render_entry_markdown_to_html(cursor, entry_dict)

    # TODO: add micron support (maybe use: https://github.com/JamesM92/micron2html)

    # TODO add pandoc support for trusted entries (there are security issues with running untrusted content through pandoc)
    #    import pypandoc
    #    return pypandoc.convert_text(
    #        entry_dict["content"], "html", format=entry_dict["markup_language"]
    #    )
    return html.escape(entry_dict["content"])


def render_entry_markdown_to_html(cursor: sqlite3.Cursor, entry_dict: dict):
    md = markdown_it.MarkdownIt().use(markdown_embed_plugin)
    md.renderer.rules["embed"] = markdown_embed_renderer(md, cursor)

    html_str = md.render(entry_dict["content"])
    html_str = html_cleaner.clean(html_str)
    return html_str


def markdown_parse_embed(src: str, pos: int) -> (str, str, str, int) | None:
    if src[pos : pos + 3] != "![[":
        return None

    start: int = pos + 3
    end: int = src.find("]]", start)
    if end == -1:
        return None

    content = src[start:end]
    if not content.strip():
        return None

    if "|" in content:
        target, alias = content.split("|", 1)
        alias = alias.strip()
    else:
        target = content
        alias = None

    if "#" in target:
        target, heading = target.split("#", 1)
        heading = heading.strip()
    else:
        heading = None

    target = target.strip()
    if not target:
        return None

    return target, heading, alias, end + 2


def markdown_embed_inline_rule(
    state: markdown_it.rules_inline.StateInline, silent: bool
) -> bool:
    result = markdown_parse_embed(state.src, state.pos)
    if result is None:
        return False

    target, heading, alias, end_pos = result

    if not silent:
        token = state.push("embed", "", 0)
        token.meta = {"target": target, "heading": heading, "alias": alias}
        token.markup = state.src[state.pos : end_pos]

    state.pos = end_pos
    return True


def markdown_embed_block_rule(
    state: markdown_it.rules_inline.StateBlock,
    start_line: int,
    end_line: int,
    silent: bool,
) -> bool:
    if state.sCount[start_line] - state.blkIndent >= 4:
        return False  # indent

    start_of_line: int = state.bMarks[start_line] + state.tShift[start_line]
    end_of_line: int = state.eMarks[start_line]
    line: str = state.src[start_of_line:end_of_line]

    result = markdown_parse_embed(line, 0)
    if result is None:
        return False

    target, heading, alias, end_pos = result

    if line[end_pos:].strip() != "":
        return False  # other content on this line

    if not silent:
        token = state.push("embed", "", 0)
        token.meta = {"target": target, "heading": heading, "alias": alias}
        token.block = True
        token.map = [start_line, start_line + 1]
        token.markup = line.strip()

    state.line = start_line + 1
    return True


def markdown_embed_plugin(md: markdown_it.MarkdownIt):
    md.inline.ruler.before("link", "embed", markdown_embed_inline_rule)
    md.block.ruler.before(
        "paragraph",
        "embed",
        markdown_embed_block_rule,
        {"alt": ["paragraph", "reference", "blockquote", "list"]},
    )


def markdown_parse_heading(line: str) -> (int, str) | None:
    """Returns (level, text) if line is a heading, else None."""
    level = 0
    while level < len(line) and line[level] == "#":
        level += 1
    if level == 0 or level > 6:
        return None
    if level >= len(line) or line[level] != " ":
        return None
    return level, line[level:].strip()


def markdown_extract_section(src: str, heading: str) -> str:
    """Extract the section of content under heading from markdown src."""
    lines = src.splitlines()
    output = []
    capturing = False
    level = None

    for line in lines:
        parsed = markdown_parse_heading(line)
        if parsed:
            heading_level, heading_text = parsed
            if capturing and heading_level <= level:
                break
            if heading_text == heading:
                capturing = True
                level = heading_level
                continue
        if capturing:
            output.append(line)

    return "\n".join(output)


def markdown_embed_renderer(
    md: markdown_it.MarkdownIt, cursor: sqlite3.Cursor, max_depth: int = 6
):
    stack: list[str] = []

    def render_embed(tokens, idx: int, options, env):
        meta = tokens[idx].meta
        target, heading, _alias = meta["target"], meta["heading"], meta["alias"]

        entry_id = quasilattice.database.resolve_entry_alias(cursor, target)
        if entry_id is None or entry_id in stack or len(stack) >= max_depth:
            return f"[[{html.escape(target)}]]"

        entry_dict = quasilattice.database.read_entry_by_id(cursor, entry_id)
        if entry_dict is not None and "content" in entry_dict:
            content = entry_dict["content"]
        else:
            return f"[[{html.escape(target)}]]"
        if heading:
            content = markdown_extract_section(content, heading)

        stack.append(entry_id)
        html_str = md.render(content, env)
        stack.pop()

        return html_str

    return render_embed
