import os
import struct
import copy

import env
import core
import config as cfg
import wwise_hierarchy_154
import wwise_hierarchy_140

import batch_lang as lang



MAX_DISPLAY_LINE_LENGTH = 80


class CmdLnArguments:
    io_pairs: list[tuple[str, list[lang.SourceInfo]]]
    verbose: bool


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
            input_files.append(lang.SourceInfo(arg, wd))
        i += 1
    for arg in args[i:]:
        input_files.append(lang.SourceInfo(arg, wd))
    if output_file != None:
        r.io_pairs.append((output_file, input_files))
    return r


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
    instr = lang.interpret_instr(instr_words)
    if instr == None:
        match len(instr_words):
            case 0: raise(lang.BadInstrError(None, "empty instruction"))
            case 1: raise(lang.BadInstrError(None, f"bad instruction: {instr_words[1]}"))
            case 2: raise(lang.BadInstrError(None, "bad instruction: {} {}"       .format(*instr_words[:2])))
            case 3: raise(lang.BadInstrError(None, "bad instruction: {} {} {}"    .format(*instr_words[:3])))
            case _: raise(lang.BadInstrError(None, "bad instruction: {} {} {} ...".format(*instr_words[:3])))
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
            raise lang.BadInstrError(None, "unimplemented instruction")


def run_script(ctx: ScriptContext, script_filename: str, output_file: str, *, wd_rel_root: str | None = None):
    ctx.soft_reset(wd_rel_root = wd_rel_root)
    with open(script_filename, "rt") as file:
        rdr = lang.LineBuffer(file)
        for instr in rdr.fetch_instructions():
            try:
                run_instr(ctx, instr)
            except lang.BadInstrError as e:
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


def build_patch(app_state: cfg.Config, output_file: str | None, sources: list[lang.SourceInfo], *, verbose = True):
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
