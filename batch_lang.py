import os
from dataclasses import dataclass
from io import StringIO



WHITESPACE_CHARS = { " ", "\t" }
QUOTE_CHARS = { "'", "\"", "`" }
SPECIAL_CHARS = set.update(WHITESPACE_CHARS, QUOTE_CHARS, { "\\" })


@dataclass
class ParsingContext:
    line: int = 0
    column: int = 0

    def move_forward(self, n=1):
        self.column += n

    def new_line(self, lines=1):
        self.column = 0
        self.line += 1


class ParseError(Exception):
    context: ParsingContext

    def __init__(self, ctx, msg):
        super().__init__(msg)
        self.context = ctx


@dataclass
class SourceInfo:
    src_file: str
    wd: str


class LineBuffer:
    _stored_partial_instr: list[str] | None
    file: None
    _line_ctr: int
    _eof: bool

    def __init__(self, file):
        self._stored_partial_instr = None
        self.file = file
        self._line_ctr = 0
        self._eof = False

    def current_line(self) -> int:
        return self._line_ctr

    def _fetch_partial_instr(self) -> str:
        if self._eof:
            return None
        ln = self.file.readline()
        if ln:
            ln = parse_instr(self._line_ctr, ln.rstrip("\r\n"))
            return ln
        else:
            self._eof = True
            return None

    def fetch_instruction(self) -> list[str] | None:
        r = self._stored_partial_instr
        if r == None:
            r = [ ]
        else:
            self._stored_partial_instr = None
        while True:
            partial_instr = self._fetch_partial_instr()
            if partial_instr == None:
                if len(r) > 0:
                    self._line_ctr += 1
                    return r
                else:
                    return None
            if len(partial_instr) > 0:
                self._line_ctr += 1
                if partial_instr[0] == "...":
                    r += partial_instr[1:]
                else:
                    if len(r) > 0:
                        self._stored_partial_instr = partial_instr
                        return r
                    else:
                        r += partial_instr
        return r

    def fetch_instructions(self):
        i = self.fetch_instruction()
        while i != None:
            yield i
            i = self.fetch_instruction()


def parse_instr(line_ctr: int, line: str) -> list[str]:
    line_len = len(line)
    words = []
    word_buffer = StringIO()
    i = 0
    escape = False
    quote = None
    def get_buf_size(buf):
        buf.seek(0, os.SEEK_END)
        return buf.tell()
    while i < line_len:
        chr = line[i]
        chr_is_whitespace = (chr in WHITESPACE_CHARS)
        chr_matches_cur_quote = (chr == quote)
        chr_is_quote = (chr in QUOTE_CHARS)
        chr_begins_quote = (chr_is_quote and quote == None)
        chr_is_special = chr_is_whitespace or chr_begins_quote or chr_matches_cur_quote
        buf_size = get_buf_size(word_buffer)
        if escape:
            if chr_is_special or chr == "\\":
                word_buffer.write(chr)
                escape = False
            else:
                raise ParseError(ParsingContext(line_ctr, i), f"trying to escape non-special character '{chr}'")
        else:
            if chr_begins_quote:
                quote = chr
            elif chr_matches_cur_quote:
                quote = None
            elif chr == "\\":
                escape = True
            elif quote == None:
                if chr_is_whitespace:
                    buf_size = get_buf_size(word_buffer)
                    if buf_size > 0:
                        words.append(word_buffer.getvalue())
                        word_buffer = StringIO()
                elif chr == "#":
                    if get_buf_size(word_buffer) > 0:
                        words.append(word_buffer.getvalue())
                    return words
                else:
                    word_buffer.write(chr)
            elif chr == "\\":
                word_buffer.write(chr)
            else:
                word_buffer.write(chr)
        i += 1
    if get_buf_size(word_buffer) > 0:
        words.append(word_buffer.getvalue())
    return words


def interpret_instr(instr) -> tuple(str, list[str], list[str]):
    # This function would be a bit faster and possibly
    # much more readable if it was a FSM
    """
    Returns a tuple containing:
    - a string describing the command;
    - a list of arguments, or None if no non-variadic argument is expected;
    - a list containing values of the variadic argument, or None if no
      variadic argument is expected.
    """
    VARIADIC = "\x1b"
    def match_word_seq(lh: list[str], *rh_match_lists: tuple(str | list[str])):
        """
        Matches the first argument's list against each word or alternative words
        of each other argument; returns True IIF they match.

        For example:
        `match_word_seq(["foo", "bar"],            "foo", "bar")          == True`
        `match_word_seq(["foo", "bar"],            "foo", ["foo", "bar"]) == True`
        `match_word_seq(["foo", "bar"],            "foo", "foo")          == False`
        `match_word_seq(["foo", "bar", "foobar"],  "foo", VARIADIC)       == True`
        """
        lh_len = len(lh)
        rh_len = len(rh_match_lists)
        if rh_match_lists[-1] == VARIADIC:
            rh_match_lists = (*rh_match_lists[:-1], None)
            if lh_len < rh_len-1:
                return False
        for i in range(0, rh_len):
            rh_does_match = False
            rh_list = rh_match_lists[i]
            if type(rh_list) == str:
                rh_list = [ rh_list ]
            elif rh_list == None:
                continue
            for rh_i in rh_list:
                if rh_i == None or lh[i] == rh_i:
                    rh_does_match = True
                    break
            if not rh_does_match:
                return False
        return True
    # ---
    instr_len = len(instr)
    if match_word_seq(instr, "use", ["archive", "archives"], VARIADIC):
        return ("use archive", None, instr[2:])
    elif match_word_seq(instr, "new", "set", None):
        return ("new set", [instr[2]], None)
    elif match_word_seq(instr, "assign", "to", None, VARIADIC):
        return ("assign to", [instr[2]], instr[3:])
    elif match_word_seq(instr, "append", "to", None, VARIADIC):
        return ("append to", [instr[2]], instr[3:])
    elif match_word_seq(instr, None, "gain", None, "db", "to", None, VARIADIC):
        match instr[0]:
            case "set": is_rel = False
            case "add": is_rel = True
            case _: return None
        if instr_len > 6:
            match instr[5]:
                case "sequence" | "sequences":
                    return ("set gain by list", [is_rel, "seq", instr[2]], instr[6:])
                case "cue" | "cues":
                    return ("set gain by list", [is_rel, "cue", instr[2]], instr[6:])
                case "each":
                    if instr_len < 8: return None
                    dst_spec = instr[6:]
                    if match_word_seq(dst_spec, "sequence", "in", None):
                        return ("set gain by ref", [is_rel, "seq", instr[8], instr[2]], None)
                    elif match_word_seq(dst_spec, "cue", "in", None):
                        return ("set gain by ref", [is_rel, "cue", instr[8], instr[2]], None)
                    else: return
                case _: return None
        else: return
    elif instr_len >= 1:
        instr_fam = instr[0]
        instr = instr[1:]
        match instr_fam:
            case "wd":
                if match_word_seq(instr, "rel"):
                    return ("wd rel", [instr[1]], None)
                elif match_word_seq(instr, "home"):
                    return ("wd home", [instr[1]], None)
            case "replace":
                if match_word_seq(instr, None, "with", None):
                    return ("replace one", [instr[0], instr[2]], None)
                elif match_word_seq(instr, "cues", "in", None, "with", VARIADIC):
                    return ("replace many", [instr[2]], instr[4:])
                if match_word_seq(instr, "sequence", None, "with", VARIADIC):
                    return ("replace sequence", [instr[1]], instr[3:])
            case "set":
                if match_word_seq(instr, "sequence", None, "random"):
                    return ("set sequence random", [instr[1]], None)
                elif match_word_seq(instr, "sequence", None, "not", "random"):
                    return ("set sequence not random", [instr[1]], None)
            case _:
                return None

    return None
