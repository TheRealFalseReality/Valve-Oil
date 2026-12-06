from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SECTION_RE = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*(?:[#;].*)?$")
OPTION_RE = re.compile(
    r"^(?P<indent>\s*)(?P<key>[A-Za-z0-9_.-]+)(?P<sep>\s*[:=]\s*)(?P<rest>.*?)(?P<newline>\r?\n?)$"
)
COMMENT_PREFIXES = ("#", ";")
# A set_options patch's expected or recorded value for an option its section doesn't have: installing the patch adds
# the option, and putting the expected value back removes it.
OPTION_ABSENT = "__VO_OPTION_ABSENT__"
# Klipper reads everything from this line on as SAVE_CONFIG data, and ignores all of it if anything else follows.
AUTOSAVE_HEADER = "#*# <---------------------- SAVE_CONFIG ---------------------->"


class TargetResolutionError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SectionSpan:
    name: str
    header_index: int
    option_start: int
    option_end: int


@dataclass(frozen=True)
class ResolvedOption:
    value: str
    line_index: int
    line: str
    prefix: str
    comment_suffix: str
    newline: str


@dataclass(frozen=True)
class ResolvedSection:
    name: str
    header_index: int
    end_index: int
    text: str


@dataclass(frozen=True)
class ParsedOptionLine:
    key: str
    value: str
    prefix: str
    comment_suffix: str
    newline: str



def read_text(path: Path) -> str:
    with path.open("r", encoding="utf-8") as handle:
        return handle.read()




def has_section(text: str, section_name: str) -> bool:
    return any(span.name == section_name for span in _parsed(text)[1])



@lru_cache(maxsize=8)
def _parsed(text: str) -> tuple[tuple[str, ...], tuple[SectionSpan, ...]]:
    # A patch run resolves many options in the same file text; its lines and sections are found once.
    lines = text.splitlines(keepends=True)
    return tuple(lines), tuple(_section_spans(lines))



def resolve_unique_section(text: str, section_name: str) -> ResolvedSection:
    lines, spans = _parsed(text)
    sections = [span for span in spans if span.name == section_name]
    if not sections:
        raise TargetResolutionError("missing")
    if len(sections) > 1:
        raise TargetResolutionError("ambiguous")
    section = sections[0]
    return ResolvedSection(
        name=section.name,
        header_index=section.header_index,
        end_index=section.option_end,
        text="".join(lines[section.header_index:section.option_end]),
    )



def resolve_unique_option(text: str, section_name: str, option_name: str) -> ResolvedOption:
    lines = _parsed(text)[0]
    section = resolve_unique_section(text, section_name)
    matches: list[ResolvedOption] = []
    for line_index in range(section.header_index + 1, section.end_index):
        parsed = parse_option_line(lines[line_index])
        if parsed is None or parsed.key != option_name:
            continue
        matches.append(
            ResolvedOption(
                value=parsed.value,
                line_index=line_index,
                line=lines[line_index],
                prefix=parsed.prefix,
                comment_suffix=parsed.comment_suffix,
                newline=parsed.newline,
            )
        )
    if not matches:
        raise TargetResolutionError("missing")
    if len(matches) > 1:
        raise TargetResolutionError("ambiguous")
    return matches[0]



def option_value(text: str, section_name: str, option_name: str, *, absent_ok: bool = False) -> str:
    """The option's value; OPTION_ABSENT when absent_ok and its section, found once, doesn't have it."""
    try:
        return resolve_unique_option(text, section_name, option_name).value
    except TargetResolutionError as exc:
        if absent_ok and exc.reason == "missing":
            resolve_unique_section(text, section_name)
            return OPTION_ABSENT
        raise


def set_option_value(text: str, section_name: str, option_name: str, desired_value: str, *,
                     add_missing: bool = False) -> str:
    """Set the option's value. OPTION_ABSENT removes the option. With add_missing, an option the section doesn't have
    is added after its last option; otherwise it raises TargetResolutionError("missing")."""
    lines = text.splitlines(keepends=True)
    try:
        resolved = resolve_unique_option(text, section_name, option_name)
    except TargetResolutionError as exc:
        if exc.reason != "missing":
            raise
        if desired_value == OPTION_ABSENT:
            resolve_unique_section(text, section_name)
            return text
        if not add_missing:
            raise
        return _add_option(text, section_name, option_name, desired_value)
    if desired_value == OPTION_ABSENT:
        del lines[resolved.line_index]
    else:
        lines[resolved.line_index] = (
            f"{resolved.prefix}{desired_value}{resolved.comment_suffix}{resolved.newline}"
        )
    return "".join(lines)


def _add_option(text: str, section_name: str, option_name: str, value: str) -> str:
    lines = list(_parsed(text)[0])
    section = resolve_unique_section(text, section_name)
    # After the section's last option line or value continuation, ahead of the comments and blank lines that follow.
    index = section.header_index + 1
    for line_index in range(section.header_index + 1, section.end_index):
        stripped = lines[line_index].lstrip()
        if stripped and not stripped.startswith(COMMENT_PREFIXES):
            index = line_index + 1
    newline = "\r\n" if "\r\n" in text else "\n"
    if index > 0 and not lines[index - 1].endswith("\n"):
        lines[index - 1] += newline
    lines.insert(index, f"{option_name}: {value}{newline}")
    return "".join(lines)




def delete_section(text: str, section_name: str) -> str:
    lines = text.splitlines(keepends=True)
    resolved = resolve_unique_section(text, section_name)
    del lines[resolved.header_index:resolved.end_index]
    return "".join(lines)



def append_section(text: str, section_text: str) -> str:
    """Add a section at the end of the file's regular config, ahead of any SAVE_CONFIG block."""
    # QIDI ships some printers' configs with CRLF line endings; a restored section keeps the file's.
    crlf = "\r\n" in text
    if crlf:
        section_text = section_text.replace("\r\n", "\n").replace("\n", "\r\n")
    newline = "\r\n" if crlf else "\n"
    lines = text.splitlines(keepends=True)
    header_index = _autosave_header_index(lines)
    if header_index is None:
        separator = "" if not text or text.endswith("\n") else newline
        return text + separator + section_text
    if not section_text.endswith("\n"):
        section_text += newline
    return "".join(lines[:header_index]) + section_text + "".join(lines[header_index:])


def normalized_section_sha256(section_text: str) -> str:
    return hashlib.sha256(_normalize_section_for_hash(section_text).encode("utf-8")).hexdigest()



def parse_option_line(raw_line: str) -> ParsedOptionLine | None:
    stripped = raw_line.lstrip()
    if not stripped or stripped.startswith(COMMENT_PREFIXES):
        return None
    if SECTION_RE.match(raw_line):
        return None
    match = OPTION_RE.match(raw_line)
    if not match:
        return None
    key = match.group("key").strip()
    rest = match.group("rest")
    value_part, comment_suffix = _split_value_and_comment(rest)
    return ParsedOptionLine(
        key=key,
        value=value_part.strip(),
        prefix=match.group("indent") + key + match.group("sep"),
        comment_suffix=comment_suffix,
        newline=match.group("newline"),
    )



def _autosave_header_index(lines: list[str]) -> int | None:
    for index, line in enumerate(lines):
        if line.strip() == AUTOSAVE_HEADER:
            return index
    return None



def _section_spans(lines: list[str]) -> list[SectionSpan]:
    sections: list[SectionSpan] = []
    current_name = None
    current_header_index = None
    current_start = None
    for index, line in enumerate(lines):
        if current_name is not None and line.strip() == AUTOSAVE_HEADER:
            # The SAVE_CONFIG block belongs to no section.
            sections.append(
                SectionSpan(
                    name=current_name,
                    header_index=current_header_index,
                    option_start=current_start,
                    option_end=index,
                )
            )
            current_name = None
            continue
        stripped = line.lstrip()
        if not stripped or stripped.startswith(COMMENT_PREFIXES):
            continue
        match = SECTION_RE.match(line)
        if match:
            if current_name is not None:
                sections.append(
                    SectionSpan(
                        name=current_name,
                        header_index=current_header_index,
                        option_start=current_start,
                        option_end=index,
                    )
                )
            current_name = match.group("name").strip()
            current_header_index = index
            current_start = index + 1
    if current_name is not None:
        sections.append(
            SectionSpan(
                name=current_name,
                header_index=current_header_index,
                option_start=current_start,
                option_end=len(lines),
            )
        )
    return sections



def _split_value_and_comment(rest: str) -> tuple[str, str]:
    for index, char in enumerate(rest):
        if char not in COMMENT_PREFIXES:
            continue
        if index == 0:
            return "", " " + rest
        if rest[index - 1].isspace():
            value = rest[:index].rstrip()
            return value, rest[len(value) :]
    return rest.rstrip(), ""



def _normalize_section_for_hash(section_text: str) -> str:
    normalized: list[str] = []
    for line in section_text.splitlines():
        in_single = False
        in_double = False
        escaped = False
        for index, char in enumerate(line):
            if escaped:
                normalized.append(char)
                escaped = False
                continue
            if char == "\\" and (in_single or in_double):
                normalized.append(char)
                escaped = True
                continue
            if char == "'" and not in_double:
                in_single = not in_single
                normalized.append(char)
                continue
            if char == '"' and not in_single:
                in_double = not in_double
                normalized.append(char)
                continue
            if not in_single and not in_double:
                if char in COMMENT_PREFIXES and (index == 0 or line[index - 1].isspace()):
                    break
                if char.isspace():
                    continue
            normalized.append(char)
    return "".join(normalized)
