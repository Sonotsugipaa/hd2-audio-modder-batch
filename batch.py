import os
import struct
from dataclasses import dataclass
from io import StringIO
import copy

import env
import core
import config as cfg
import wwise_hierarchy_154
import wwise_hierarchy_140



WHITESPACE_CHARS = { " ", "\t" }
QUOTE_CHARS = { "'", "\"", "`" }
SPECIAL_CHARS = set.update(WHITESPACE_CHARS, QUOTE_CHARS, { "\\" })
MAX_DISPLAY_LINE_LENGTH = 80


@dataclass
class ParsingContext:
    line: int = 0
    column: int = 0

    def move_forward(self, n=1):
        self.column += n

    def new_line(self, lines=1):
        self.column = 0
        self.line += 1


@dataclass
class SourceInfo:
    src_file: str
    wd: str


class CmdLnArguments:
    io_pairs: list[tuple[str, list[SourceInfo]]]
    verbose: bool


class ParseError(Exception):
    context: ParsingContext

    def __init__(self, ctx, msg):
        super().__init__(msg)
        self.context = ctx


class BadInstrError(RuntimeError):
    line_num: int | None

    def __init__(self, line_num, msg):
        super().__init__(msg)
        self.line_num = line_num


def parse_command_line_args(args):
    if len(args) < 1:
        return None
    literal_args = False
    argn = len(args)
    i = 0
    r = CmdLnArguments()
    r.io_pairs = [ ]
    r.verbose = False
    wd = None
    input_files = [ ]
    output_file = None
    arg = None
    while (i < argn) and not literal_args:
        arg = args[i]
        if arg == "-o":
            j = i+1
            if output_file != None:
                r.io_pairs.append((output_file, input_files))
                input_files = [ ]
            if j < argn:
                output_file = args[j]
                i = j
            else:
                output_file = ""
        elif arg == "-w":
            j = i+1
            if j < argn:
                wd = args[j]
                if len(wd) < 1:
                    wd = None
                i = j
            else:
                wd = None
        elif arg == "-v":
            r.verbose = True
        elif arg == "--":
            literal_args = True
        else:
            input_files.append(SourceInfo(arg, wd))
        i += 1
    for arg in args[i:]:
        input_files.append(SourceInfo(arg, wd))
    if output_file != None:
        r.io_pairs.append((output_file, input_files))
    return r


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


def remap_list_indices(src, dst) -> list[int]:
    """
    Returns a list of contiguous integer numbers containing `dst` elements,
    starting from 0 and reaching up to `src`.

    If `src` < `dst`, the distribution of the values in the list is as uniform as possible;
    if `src` >= `dst`, the returned list is `range(0, dst)`.

    For example:
    - `remap_list_indices(3, 9)` returns `[0, 0, 0, 1, 1, 1, 2, 2, 2]`;
    - `remap_list_indices(3, 3)` returns `[0, 1, 2]`;
    - `remap_list_indices(3, 2)` returns `[0, 1]`;
    - `remap_list_indices(3, 7)` returns something similar to `[0, 0, 1, 1, 2, 2, 2]`.
    """
    if src >= dst: return range(0, dst)
    return [ (i * src // dst) for i in range(0, dst) ]


class ScriptContext:
    mod: core.Mod
    game_data_path: str
    wd_rel_root_envvar: str
    wd_rel_root: str
    working_dir: str
    sets: dict[str, set(str)]
    cue_replacements_by_cue:  dict[int, str]
    cue_replacements_by_file: dict[str, set(int)]
    set_seq_gain: dict[int, (float, bool)] # ID -> (dB gain, is relative)
    set_cue_gain: dict[int, (float, bool)] # ditto
    set_seq_random: dict[int, bool]

    def __init__(self, app_state: cfg.Config, mod: core.Mod):
        envvar = "HD2AM_BATCH_REL_ROOT"
        self.mod = mod
        self.game_data_path = app_state.game_data_path
        self.wd_rel_root_envvar = os.path.normpath(os.environ.get(envvar, ""))
        self.wd_rel_root = self.wd_rel_root_envvar
        self.working_dir = self.wd_rel_root
        self.sets = { }
        self.cue_replacements_by_cue = { }
        self.cue_replacements_by_file = { }
        self.set_seq_gain = { }
        self.set_cue_gain = { }
        self.set_seq_random = { }

    def soft_reset(self, *, wd_rel_root = None):
        if wd_rel_root == None:
            wd_rel_root = self.wd_rel_root_envvar
        self.wd_rel_root = wd_rel_root
        self.working_dir = self.wd_rel_root

    def describe(self):
        return [
            f"archives: {self.archives}",
            f"sets: {self.sets}",
            f"replacements: {self.cue_replacements_by_file}",
            f"set sequences gain: {self.set_seq_gain}",
            f"set sequences randomness: {self.set_seq_random}",
            f"set cues gain: {self.set_cue_gain}" ]

    def relative_path(self, path):
        return os.path.join(self.working_dir, path)

    def replace_cues(self, cue_list: list[int], file_list: list[str]):
        if len(file_list) < 1: return
        file_idx_remap = remap_list_indices(len(file_list), len(cue_list))
        append_repl_by_file = { }
        for (cue_idx, cue) in enumerate(cue_list):
            file = self.relative_path(file_list[file_idx_remap[cue_idx]])
            if file not in append_repl_by_file:
                append_repl_by_file[file] = { cue }
            else:
                append_repl_by_file[file].add(cue)
        for (append_file, append_cues) in append_repl_by_file.items():
            for append_cue in append_cues:
                if append_cue in self.cue_replacements_by_cue:
                    self.cue_replacements_by_file.pop(self.cue_replacements_by_cue[append_cue], None)
                self.cue_replacements_by_cue[append_cue] = append_file
                if append_file not in self.cue_replacements_by_file:
                    self.cue_replacements_by_file[append_file] = { append_cue }
                else:
                    self.cue_replacements_by_file[append_file].add(append_cue)

    def replace_seq(self, seq_id, file_list):
        sound_ids = self.mod.get_hierarchy_entry(seq_id).children.children
        cue_list = [ ]
        for sound_id in sound_ids:
            hent = self.mod.get_hierarchy_entry(sound_id)
            if not isinstance(hent, (wwise_hierarchy_154.Sound, wwise_hierarchy_140.Sound)):
                raise TypeError(f"hierarchy entry {sound_id} is not a Sound")
            srcs = hent.sources
            for src in srcs:
                if not isinstance(src, (wwise_hierarchy_154.BankSourceStruct, wwise_hierarchy_140.BankSourceStruct)):
                    raise TypeError(f"hierarchy entry {src.hierarchy_id} is not a BankSourceStruct")
                cue_list.append(src.source_id)
        self.replace_cues(cue_list, file_list)


def get_cue_gain(mod, cue_id, *, assume_zero = False):
    audio = mod.get_audio_source(cue_id)
    parent_base_params = [ ]
    for parent in [p for p in audio.parents if isinstance(p, (wwise_hierarchy_154.Sound, wwise_hierarchy_140.Sound, wwise_hierarchy_140.MusicTrack, wwise_hierarchy_154.MusicTrack))]:
        parent_base_params.append(copy.deepcopy(parent.baseParam))
    gain_val = 0.0 if assume_zero else None
    for i, parent_base_param in enumerate(parent_base_params):
        props = parent_base_param.propBundle
        if 0x05 in props.pIDs:  # makeup gain is ID 5
            gain_val = float(struct.unpack("<f", props.pValues[props.pIDs.index(0x05)])[0])
            break
    return gain_val


def set_cue_gain(mod, cue_id, gain):
    audio = mod.get_audio_source(cue_id)
    parent_base_params = [ ]
    parents = [ ]
    for parent in [p for p in audio.parents if isinstance(p, (wwise_hierarchy_154.Sound, wwise_hierarchy_140.Sound, wwise_hierarchy_140.MusicTrack, wwise_hierarchy_154.MusicTrack))]:
        parent_base_params.append(copy.deepcopy(parent.baseParam))
        parents.append(parent)
    for base_param in parent_base_params:
        if 0x05 in base_param.propBundle.pIDs:
            base_param.propBundle.set_prop_value_float_by_pid(0x05, gain)
        elif gain != 0.0:
            base_param.propBundle.add_prop_value_float(0x05, gain)
    if len(parents) > 0:
        for i, parent in enumerate(parents):
            parent.set_data(baseParam = parent_base_params[i])


def get_seq_gain(mod, seq_id, *, assume_zero = False):
    hent = mod.get_hierarchy_entry(seq_id)
    props = hent.baseParam.propBundle
    if 0x05 in props.pIDs:
        return float(struct.unpack("<f", props.pValues[props.pIDs.index(0x05)])[0])
    else:
        return 0.0 if assume_zero else None


def set_seq_gain(mod, seq_id, gain):
    hent = mod.get_hierarchy_entry(seq_id)
    base_param = copy.deepcopy(hent.baseParam)
    if 0x05 in base_param.propBundle.pIDs:
        base_param.propBundle.set_prop_value_float_by_pid(0x05, gain)
    elif gain != 0.0:
        base_param.propBundle.add_prop_value_float(0x05, gain)
    hent.set_data(baseParam = base_param)


def set_seq_random(mod, seq_id, value):
    hent = mod.get_hierarchy_entry(seq_id)
    playlist_setting = copy.deepcopy(hent.playListSetting)
    playlist_setting.eMode = 0 if value else 1 # 1 means NOT random!?
    hent.set_data(baseParam = hent.baseParam, playListSetting = playlist_setting)


def run_instr(ctx: ScriptContext, instr_words: list[str]):
    def expand_set(ctx, name):
        if name not in ctx.sets:
            raise KeyError(f"set '{name}' does not exist")
        return ctx.sets[name]
    if len(instr_words) < 1:
        raise ValueError("empty instruction")
    instr = interpret_instr(instr_words)
    if instr == None:
        match len(instr_words):
            case 0: raise(BadInstrError(None, "empty instruction"))
            case 1: raise(BadInstrError(None, f"bad instruction: {instr_words[1]}"))
            case 2: raise(BadInstrError(None, "bad instruction: {} {}"       .format(*instr_words[:2])))
            case 3: raise(BadInstrError(None, "bad instruction: {} {} {}"    .format(*instr_words[:3])))
            case _: raise(BadInstrError(None, "bad instruction: {} {} {} ...".format(*instr_words[:3])))
    match instr[0]:
        case "wd rel":
            ctx.working_dir = os.path.join(ctx.wd_rel_root, os.path.normpath(instr[1][0]))
        case "wd home":
            envvar = "USERPROFILE" if (env.SYSTEM == "Windows") else "HOME"
            if envvar not in os.environ:
                raise RuntimeError(f"environment variable '{envvar}' not set")
            ctx.working_dir = os.path.normpath(os.path.join(os.environ[envvar], instr[1][0]))
        case "use archive":
            for archive_id in instr[2]:
                archive_file = os.path.join(ctx.game_data_path, archive_id)
                if not ctx.mod.load_archive_file(archive_file):
                    print(f"Couldn't find archive '{archive_id}'")
        case "new set":
            ctx.sets[instr[1][0]] = set()
        case "assign to":
            ctx.sets[instr[1][0]] = set(instr[2])
        case "append to":
            set_name = instr[1][0]
            if set_name not in ctx.sets:
                ctx.sets[set_name] = set(instr[2])
            else:
                ctx.sets[set_name].update(instr[2])
        case "replace one":
            cue = int(instr[1][0])
            file = os.path.join(ctx.working_dir, instr[1][1])
            if cue in ctx.cue_replacements_by_cue:
                ctx.cue_replacements_by_file.pop(ctx.cue_replacements_by_cue[cue], None)
            ctx.cue_replacements_by_cue[cue] = file
            if file not in ctx.cue_replacements_by_file:
                ctx.cue_replacements_by_file[file] = { cue }
            else:
                ctx.cue_replacements_by_file[file].add(cue)
        case "replace many":
            cue_list = [ int(i) for i in expand_set(ctx, instr[1][0]) ]
            file_list = instr[2]
            ctx.replace_cues(cue_list, file_list)
        case "replace sequence":
            seq_id = int(instr[1][0])
            ctx.replace_seq(seq_id, instr[2])
        case "set gain by list":
            is_rel = instr[1][0]
            target = ctx.set_seq_gain if (instr[1][1] == "seq") else ctx.set_cue_gain
            gain = float(instr[1][2])
            for cue in instr[2]:
                target[int(cue)] = (gain, is_rel)
        case "set gain by ref":
            is_rel = instr[1][0]
            target = ctx.set_seq_gain if (instr[1][1] == "seq") else ctx.set_cue_gain
            gain = float(instr[1][3])
            for cue in expand_set(ctx, instr[1][2]):
                target[int(cue)] = (gain, is_rel)
        case "set sequence random":
            ctx.set_seq_random[int(instr[1][0])] = True
        case "set sequence not random":
            ctx.set_seq_random[int(instr[1][0])] = False
        case _:
            raise BadInstrError(None, "unimplemented instruction")


def run_script(ctx: ScriptContext, script_filename: str, output_file: str, *, wd_rel_root: str | None = None):
    ctx.soft_reset(wd_rel_root = wd_rel_root)
    with open(script_filename, "rt") as file:
        rdr = LineBuffer(file)
        for instr in rdr.fetch_instructions():
            try:
                run_instr(ctx, instr)
            except BadInstrError as e:
                if e.line_num == None:
                    e.line_num = rdr.current_line()
                raise


def print_cue_replacements(replacements):
    def print_ln(ln):
        print(f"    {ln[0]}", end='')
        for cue in ln[1:]:
            print(f" {cue}", end='')
        print()
    print("Replacing the following cues...")
    for repl_file in replacements:
        print("  ", end='')
        print(repl_file)
        ln = [ ]
        ln_len = 3
        for repl_cue in replacements[repl_file]:
            repl_cue = str(repl_cue)
            repl_cue_len = len(repl_cue)
            if ln_len + repl_cue_len > MAX_DISPLAY_LINE_LENGTH:
                if len(ln) == 0:
                    print(f"    {repl_cue}")
                else:
                    print_ln(ln)
                    ln = [ repl_cue ]
                    ln_len = 3 + repl_cue_len
            else:
                ln.append(repl_cue)
                ln_len += repl_cue_len
        if len(ln) > 0:
            print_ln(ln)


def build_patch(app_state: cfg.Config, output_file: str | None, sources: list[SourceInfo], *, verbose = True):
    import_error_is_critical = True # may be opt-out from the command line in the future
    mod_handler = core.ModHandler.get_instance(None)
    mod_handler.create_new_mod("default")
    mod = mod_handler.get_active_mod()
    try:
        match output_file:
            case None:
                raise ValueError("no output specified")
            case "":
                raise ValueError("null output specified")
        ctx = ScriptContext(app_state, mod)
        for src in sources:
            print(f"Running batch script '{src.src_file}'...")
            run_script(ctx, src.src_file, output_file, wd_rel_root = src.wd)

        if verbose:
            print_cue_replacements(ctx.cue_replacements_by_file)

        if import_error_is_critical:
            mod.import_files(ctx.cue_replacements_by_file)
        else:
            # One import for each file: if one file is missing, the rest can
            # still be imported
            for repl_file in ctx.cue_replacements_by_file:
                single_repl = { repl_file: ctx.cue_replacements_by_file[repl_file] }
                try:
                    mod.import_files(single_repl)
                except OSError as e:
                    print(f"Skipping replacement from '{repl_file}':  {e}")

        for cue in ctx.set_cue_gain:
            (value, is_relative) = ctx.set_cue_gain[cue]
            add = get_cue_gain(mod, cue, assume_zero = True) if is_relative else 0.0
            set_cue_gain(mod, cue, add + value)
        for seq in ctx.set_seq_gain:
            (value, is_relative) = ctx.set_seq_gain[seq]
            add = get_seq_gain(mod, seq, assume_zero = True) if is_relative else 0.0
            set_seq_gain(mod, seq, add + value)
        for seq in ctx.set_seq_random:
            set_seq_random(mod, seq, ctx.set_seq_random[seq])

        output_path = os.path.split(output_file)
        print("Writing patch in '{}' as '{}'".format(*output_path))
        mod.write_patch(*output_path)
    finally:
        mod_handler.delete_mod(mod)



def run(app_state: cfg.Config, cmdln_args: CmdLnArguments):
    for pair in cmdln_args.io_pairs:
        build_patch(app_state, *pair, verbose = cmdln_args.verbose)

if __name__ == "__main__":
    print(parse_command_line_args(["this", "-o", "o1", "i1", "-o", "o2", "i1", "--", "-o", "i2"]))
