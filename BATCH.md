# Batch operations

It is possible to run batch operations through the command line without using the graphical interface, by using batch scripts.

## Batch script language

A script is a sequence of instructions:  
each instruction may span a single line, or
multiple lines if every line after the first is preceded by an ellipsis (`...`).

For example, the following code blocks are all semantically identical instructions:

```
use archives 00001 00002 00003
```

---

```
use archives 00001
...          00002
...          00003
```

---

```
use archives
... 00001 00002 00003
```

---

```
use
... archives 00001 00002 00003
```

Lists of arbitrary strings (hereinafter "**words**"), such as filenames, are all separated by whitespaces:  
words that include whitespaces can be delimited using quotes, double quotes or backticks;  
alternatively, each whitespace can be escaped with a backslash.

For example, the following words are equivalent:

- `C:/Users/John\ Doe\ 1998`
- `"C:/Users/John Doe 1998"`
- `'C:/Users/John Doe 1998'`
- (markdown is finnicky with escaped backticks (\`), but you get the idea)

In every line, everything after a hash (#) is ignored.

### Types of instructions

- `wd rel PATH`:  
  changes the script's working directory to `PATH`, relative to the path specified by the environment variable `HD2AM_BATCH_REL_ROOT`; if said variable is not set, the working directory of the process is used instead
- `wd home PATH`:  
  changes the script's working directory to `PATH`, relative to the user's home
- `use archive ARCHIVE_NAME...` or  
  `use archives ARCHIVE_NAME...`:  
  load the specified archives from the game's data directory ("archive" and "archives" are equivalent - multiple archives can be loaded with `use archive AR_1 AR_2 AR_3`)
- `new set SET_NAME`:  
  creates an empty set named `SET_NAME`
- `assign to SET_NAME VALUE...`:  
  assigns the given values to the set named `SET_NAME`
- `append to SET_NAME VALUE...`:  
  appends the given values to the set named `SET_NAME`
- `replace CUE_ID with FILE`:  
  imports `FILE` over the cue `CUE_ID`
- `replace cues in SET_NAME with FILE...`:  
  imports files listed in `FILE...` over each cue in the set `SET_NAME`;
  if the set of cues is bigger than the list of files, the latter is "stretched" to fit the former
- `replace sequence SEQ_ID with FILE...`:  
  same as above, but cues in the given Wwise sequence will be replaced instead of those assigned to a set
- `set sequence SEQ_ID random`:  
  specify that cues in the sequence should play in random order
- `set sequence SEQ_ID not random`:  
  specify that cues in the sequence should play in sequential order
- `set gain GAIN db to sequence SEQ_ID...` or  
  `set gain GAIN db to sequences SEQ_ID...`:  
  set the make-up gain of the given sequences
- `set gain GAIN db to cue CUE_ID...` or  
  `set gain GAIN db to cues CUE_ID...`:  
  set the make-up gain of the given cues
- `set gain GAIN db to each cue in SET_NAME`:  
  set the make-up gain of the cues in the given set
- `set gain GAIN db to each sequence in SET_NAME`:  
  set the make-up gain of the sequences in the given set
- `add gain ...`:  
  same as the matching `set gain ...` instruction, but the specified number of decibels is added to the original/current make-up gain

### Example batch file

```
use archives
... 27cb3df21f6599fd # Gunship
... 079529fe7dd7c0cb # Trooper
... 9e430d763af434c1 # env_bots

assign to  gunship_engine
... 130859057 32047585 42427440
... 418022432 642684067 949084344
... 352230493 975864829 933775856
replace cues in gunship_engine with "helicopter propellers.wem"

assign to  trooper_alert
... 308582977 441640224 484231469
... 924298843 1022900263
replace cues in trooper_alert with annoyedbot.wem

# fusion cannon shot
replace sequence 716573335
... with explosion_1.wem explosion_2.wem
...      explosion_3.wem explosion_4.wem

replace 523479376060321966 with poptop-commissar.wem

add gain  2 db to  cue       523479376060321966
add gain -3 db to  cues in   gunship_engine
add gain 99 db to  sequence  716573335
```

---

#### A note on replacing multiple cues with one instruction

When using instructions such as `replace cues in X with Y...`, if there are many cues to
replace but not enough replacements, audio_modder will automatically reuse some replacements
for multiple cues.

Consider the following script:

```
use archive 1
assign to SET1  101 102 103 104 105  # 5 cues
assign to SET3  201 202 203 204 205  # also 5 cues
replace cues in SET1 with
... 1.wem 2.wem 3.wem 4.wem 5.wem
... 6.wem 7.wem 8.wem 9.wem A.wem
replace cues in SET3 with
... A.wem BB.wem CCC.wem
```

SET1 has its cues replaced with `1.wem`, `2.wem`, `3.wem`, `4.wem`, `5.wem`;
the remaining files are ignored.

There are not enough files to use as *unique* replacements for each cue in SET2;  
instead of only replacing the first 3 cues:
- cue 201 <- `A.wem`
- cue 202 <- `A.wem`
- cue 203 <- `BB.wem`
- cue 204 <- `BB.wem`
- cue 205 <- `CCC.wem`

The actual distribution of replacements may vary, but every replacement will roughly
be assigned to the same number of cues - this is especially true for small sets of cues
and large lists of replacements.

## Running a batch script

### Cheatsheet

Command syntax:  
`audio_modder.exe [-v]? [-o OUTPUT_FILE [[-w DIR]? INPUT_FILE]...]... [-- [ODDLY_NAMED_INPUT_FILE]...]?`

Examples:  
```
audio_modder.exe -v -o 9ba.patch_0 vox_engine.txt bile_titan.txt

audio_modder.exe -o 9ba.patch_0 vox_engine.txt -o 9ba.patch_1 bile_titan.txt

audio_modder.exe -w 'C:\Users\John Doe\Hd2Modding\MySfx' -o 9ba.patch_0 vox_engine.txt bile_titan.txt

audio_modder.exe -o 9ba.patch_0 -w Hd2Modding\MySfx\Berlusconi vox_engine.txt -w Hd2Modding\MySfx\L4D_Boomer bile_titan.txt

# This will process two script files named "-o" and "-w"
audio_modder.exe -v -o 9ba.patch_0 -- -o -w
```

### Command explaination

In order to run a batch script, run the application from your shell as such:  
`audio_modder.exe -o OUTPUT_PATCH.patch_0 BATCH_SCRIPT.txt`

Multiple scripts can be used to generate a single patch file:  
`audio_modder.exe -o 9ba.patch_0 script_1.txt script_2.txt`  
... reads "*script_1.txt*" then "*script_2.txt*", and generates "*9ba.patch_0*" (and possibly "*9ba.patch_0.stream*").

Furthermore, *multiple* patch files can be generated, one for each `-o OUTPUT_FILE` option:  
`audio_modder.exe -o 9ba.patch_0 script_1.txt -o 9ba.patch_1 script_2.txt script_3.txt`  
... will:

1. generate "*9ba.patch_0*" using "*script_1.txt*";
2. reset the program's state;
3. generate "*9ba.patch_1*" using "*script_2.txt*" and "*script_3.txt*".

Note that generating multiple patches at once is **much faster** than running `audio_modder.py` once for each patch.

It is also possible to use the `-v` argument at the beginning to enable verbose output.

### Specifying the default script working directory

**TL;DR:**  
use the environment variable `HD2AM_BATCH_REL_ROOT`,  
or the `-w DIR` option at the beginning,  
or the `-w DIR` option before an input file argument to change it for the remaining ones.

---

By default, batch scripts will look for replacement audio files relatively to the
*process' working directory* (hereinafter "**CWD**");  
they may further navigate its subdirectories with the "wd rel ..." instruction.

It's possible to change the working directory as seen by every script by setting the `HD2AM_BATCH_REL_ROOT`
environment variable, which can be either an absolute path or a path relative to the CWD.

It's also possible to set the working directory *for different scripts* individually or in groups,
by using `-w DIR` options: each `-w DIR` will make every remaining script use `DIR` as their
working directory, and every subsequent `-w DIR` will override the previous one.  
`-w DIR` options supersede the `HD2AM_BATCH_REL_ROOT` environment variable, and `-w ""`
(specifying a zero-length path) will restore the working directory, as if no `-w DIR` had been specified beforehand.

For example, consider the following command (written on multiple lines for readability):
```
# This is PowerShell
Set-Location "D:"
$env:HD2AM_BATCH_REL_ROOT = "C:"
audio_modder.exe `
  -o foo.patch_0 `
    foo.txt `
  -o bar.patch_0  -w bar_sfx `
    bar_1.txt `
    bar_2.txt `
                  -w boo_sfx `
    boo_1.txt `
    boo_2.txt `
  -o bax.patch_0  -w "" `
    bax_1.txt `
    bax_2.txt
```

- `foo.txt` will look for audio files in `C:\`;
- `bar_1.txt` and `bar_2.txt` will look for audio files in `C:\bar_sfx\`;
- `boo_1.txt` and `boo_2.txt` will look for audio files in `C:\boo_sfx\`;
- `bax_1.txt` and `bax_2.txt` will look for audio files in `C:\`, like `foo_1.txt`;
- `D:\` is never used, because of `HD2AM_BATCH_REL_ROOT`, **despite the `-w ""` option**.

Note that `-o OUTPUT_FILE` arguments *do not* affect nor nullify `-w DIR` options.
