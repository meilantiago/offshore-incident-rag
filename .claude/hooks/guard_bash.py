"""PreToolUse (Bash|PowerShell): blocks approving specs, skipping git hooks, pushing to main, force pushes,
changes to the frozen evaluation set and the commands listed in scripts/harness_config.py.

The evaluation set check is a best-effort pattern check, not a shell parser. It knows the usual commands that write,
copy, move or delete files, and it misses others: paths held in variables or loops, code run by an interpreter
(`python -c`), scripts, programs that are not listed here (`curl -o`, `tar`), and commands on the whole tree
(`git restore .`). The rule holds even when the hook misses something: no agent changes eval/golden/ (constitution §6).
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path

from _hook_io import deny_tool, project_root, run_hook

import harness_config as config
from lib.repo import current_branch, is_git_repo

GOLDEN_REASON = (
    "A person curates the golden evaluation set (constitution §6): agents do not write, move or delete files in "
    "eval/golden/. Propose items in eval/candidates/; the user reviews them and moves them."
)

# Command names are compared in lower case, without directory or `.exe`.
CHANGE_DIR = {"cd", "chdir", "pushd", "set-location", "sl", "push-location"}
COPY = {"cp", "copy", "copy-item", "cpi", "install", "ln", "rsync", "xcopy"}
MOVE = {"mv", "move", "move-item", "mi"}
# Every path they name is removed or renamed, so naming the parent `eval` counts too.
REMOVE = {"rm", "rmdir", "unlink", "shred", "del", "erase", "rd", "remove-item", "ri", "rename-item", "rni", "ren"}
WRITE = {"tee", "touch", "truncate", "mkdir", "md", "clear-content", "clc"}
# PowerShell commands whose first argument is the file and the second one the content.
WRITE_FIRST = {"set-content", "sc", "add-content", "ac", "out-file", "tee-object", "new-item", "ni"}
GIT_REMOVE = {"rm", "checkout", "restore", "stash"}
EDIT_IN_PLACE = {"sed", "gsed", "perl"}
SHELLS = {"bash": False, "sh": False, "zsh": False, "pwsh": True, "powershell": True, "cmd": True}
RUN_TEXT = {"eval", "iex", "invoke-expression"}
# Words that come before the command that matters.
PREFIXES = {"sudo", "env", "time", "command", "nohup", "exec", "xargs"} | {
    *("if", "then", "elif", "else", "while", "until", "do", "!", "{")
}
PS_PATHS = ("path", "literalpath", "filepath", "destination", "name")
PS_SWITCHES = ("recurse", "force", "append", "nonewline", "noclobber", "confirm", "whatif", "passthru", "verbose", "rf")

HEREDOC_RE = re.compile(r"(?<!<)<<-?[ \t]*[\\'\"]?(\w+)['\"]?([^\n]*)\n.*?^[ \t]*\1[ \t]*$", re.S | re.M)
HERE_STRING_RE = re.compile(r"@(['\"])[ \t]*\n.*?^\1@", re.S | re.M)


def _token_re(escape: str, stop: str, group: str) -> re.Pattern[str]:
    quoted = rf""""(?:{escape}.|[^"{escape}])*"|'[^']*'"""
    return re.compile(
        rf"""(?P<comment>(?<!\S)\#[^\n]*)
        |(?P<redirect>(?:(?<!\S)[\d*]|&)?>>?[|&]?|<+)
        |(?P<pipe>\|(?!\|)&?\s*)
        |(?P<group>[{group}])
        |(?P<end>\|\||&&?|;|\n)
        |(?P<word>(?:{quoted}|{escape}.|[^\s;|&<>"'{stop}{group}])+)""",
        re.X | re.S,
    )


BASH_TOKEN_RE = _token_re(r"\\", "", "()")
PS_TOKEN_RE = _token_re("`", ",", "(){}")


def _unquote(word: str, powershell: bool) -> str:
    """Drops quotes and escaped spaces. Backslashes stay: they are path separators here, in both shells."""
    inner = r'"((?:`.|[^"`])*)"' if powershell else r'"((?:\\.|[^"\\])*)"'
    text = re.sub(rf"{inner}|'([^']*)'", lambda m: m[1] if m[1] is not None else m[2], word, flags=re.S)
    return re.sub(r"`(.)" if powershell else r"\\([\s\"'])", r"\1", text, flags=re.S)


def _statements(command: str, powershell: bool, split_groups: bool) -> Iterator[tuple[list[str], list[str], list[str]]]:
    """Yields (words, files written by redirection, words of the previous commands of the pipeline)."""
    text = command.replace("\r\n", "\n").replace("`\n" if powershell else "\\\n", " ")
    text = HERE_STRING_RE.sub("''", text) if powershell else HEREDOC_RE.sub(r"\2\n", text)
    words: list[str] = []
    written: list[str] = []
    piped: list[str] = []
    redirect = ""
    for m in (PS_TOKEN_RE if powershell else BASH_TOKEN_RE).finditer(text):
        kind = m.lastgroup
        if kind == "word":
            word = _unquote(m[0], powershell)
            if not redirect:
                words.append(word)
            elif ">" in redirect and not (redirect.endswith(">&") and re.fullmatch(r"\d|-", word)):
                written.append(word)
            redirect = ""
            continue
        redirect = m[0] if kind == "redirect" else ""
        if kind in ("comment", "redirect") or (kind == "group" and not split_groups):
            continue
        yield words, written, piped
        piped = [*piped, *words] if kind == "pipe" else piped if kind == "group" else []
        words, written = [], []
    yield words, written, piped


def _resolve(cwd: str, word: str) -> str:
    """Absolute path in lower case with `/`. A path that starts with a variable is left as it is."""
    path = word.replace("\\", "/")
    if not re.match(r"/|~|\$|[A-Za-z]:", path):
        path = f"{cwd}/{path}"
    return re.sub(r"^/([a-z])(?=/)", r"\1:", posixpath.normpath(path).lower())  # Git Bash: /c/x is C:/x


def _strip_prefixes(words: list[str], powershell: bool) -> tuple[list[str], bool]:
    """Drops assignments, `sudo`, `do`, `xargs -n 1`…; the flag says whether xargs passes the piped words on."""
    xargs = False
    while words:
        if powershell and words[1:2] == ["="]:
            words = words[2:]
        elif not powershell and re.match(r"\w+=", words[0]):
            words = words[1:]
        elif words[0] in PREFIXES:
            xargs = xargs or words[0] == "xargs"
            words = words[1:]
            while words and (words[0].startswith("-") or words[0].isdigit() or words[0] in ("{}", "%")):
                words = words[1:]
        else:
            break
    return words, xargs


def _arguments(args: list[str], powershell: bool) -> tuple[list[str], dict[str, str]]:
    """Positional arguments and the named ones that hold a path."""
    positional: list[str] = []
    named: dict[str, str] = {}
    rest = iter(args)
    for arg in rest:
        if powershell and re.match(r"-[A-Za-z]", arg):
            key, _, value = arg[1:].lower().partition(":")
            name = next((p for p in PS_PATHS if p.startswith(key)), None)
            if name:
                named[name] = value or next(rest, "")
            elif not value and not any(s.startswith(key) for s in PS_SWITCHES):
                next(rest, None)  # the value of another parameter, such as -Value or -Encoding
        elif not powershell and arg in ("-t", "--target-directory"):
            named["destination"] = next(rest, "")
        elif not powershell and arg.startswith("--target-directory="):
            named["destination"] = arg.partition("=")[2]
        elif not arg.startswith("-"):
            positional.append(arg)
    return positional, named


class _GoldenCheck:
    def __init__(self, root: Path) -> None:
        # A session in a worktree has the main checkout as its project directory.
        checkout = re.escape(_resolve("", root.as_posix())) + r"(?:/\.claude/worktrees/[^/]+)?"
        self.eval_re = re.compile(rf"{checkout}/eval(?:/([^/]+))?")

    def _inside(self, cwd: str, word: str) -> bool:
        """In any eval/golden/, or a wildcard of this repository that reaches it (`eval/*`)."""
        path = _resolve(cwd, word)
        if re.search(r"(^|/)eval/golden(/|$)", path):
            return True
        m = self.eval_re.match(path)
        return bool(m and m[1] and fnmatchcase("golden", m[1]))

    def _covers(self, cwd: str, word: str) -> bool:
        return self._inside(cwd, word) or bool(self.eval_re.fullmatch(_resolve(cwd, word)))

    def changes(self, command: str, powershell: bool, cwd: str) -> bool:
        # Two readings: `$(…)` as commands of their own, and as arguments of the command around them.
        for split_groups in (True, False):
            here = cwd
            for words, written, piped in _statements(command, powershell, split_groups):
                if any(self._inside(here, w) for w in written):
                    return True
                argv, xargs = _strip_prefixes(words, powershell)
                if not argv:
                    continue
                name = argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
                if name in CHANGE_DIR:
                    positional, named = _arguments(argv[1:], powershell)
                    here = _resolve(here, next(iter([*named.values(), *positional]), "."))
                elif self._command_changes(name, argv[1:], powershell, here, piped if powershell or xargs else []):
                    return True
        return False

    def _command_changes(self, name: str, args: list[str], powershell: bool, cwd: str, piped: list[str]) -> bool:
        if name == "git":
            return self._git_changes(args, cwd)
        if name in RUN_TEXT:
            return self.changes(" ".join(args), powershell, cwd)
        if name in SHELLS:
            flag = next((i for i, a in enumerate(args) if re.fullmatch(r"-[a-z]*c|-command|//?c", a.lower())), None)
            return flag is not None and self.changes(" ".join(args[flag + 1 :]), SHELLS[name], cwd)
        if name == "find":
            return self._find_changes(args, cwd)
        if name in EDIT_IN_PLACE:
            return self._edits_in_place(args, cwd)
        positional, named = _arguments(args, powershell)
        paths = [named[k] for k in ("path", "literalpath", "filepath") if k in named]
        if name in COPY or name in MOVE:
            sources = [*paths, *positional]
            target = named.get("destination")
            if target is None and len(sources) > 1 and positional:
                target = positional[-1]
                sources = [*paths, *positional[:-1]]
            if target is not None and (
                self._inside(cwd, target)
                or (self._covers(cwd, target) and any(_name(s).lower() == "golden" for s in sources))
            ):
                return True
            return name in MOVE and any(self._covers(cwd, s) for s in [*sources, *piped])
        if name in REMOVE:
            return any(self._covers(cwd, p) for p in [*paths, *positional, *piped])
        if name in WRITE:
            return any(self._inside(cwd, p) for p in [*paths, *positional])
        if name in WRITE_FIRST:
            target = next(iter([*paths, *positional]), ".")
            return self._inside(cwd, f"{target}/{named.get('name', '')}")
        return False

    def _git_changes(self, args: list[str], cwd: str) -> bool:
        while args and args[0].startswith("-"):
            if args[0] == "-C" and len(args) > 1:
                cwd = _resolve(cwd, args[1])
            args = args[2:] if args[0] in ("-C", "-c") else args[1:]
        if not args:
            return False
        if args[0] == "mv":
            return self._command_changes("mv", args[1:], False, cwd, [])
        return args[0] in GIT_REMOVE and any(self._covers(cwd, a) for a in args[1:] if not a.startswith("-"))

    def _find_changes(self, args: list[str], cwd: str) -> bool:
        first_test = next((i for i, a in enumerate(args) if a.startswith("-")), len(args))
        roots = args[:first_test] or ["."]
        if "-delete" in args and any(self._covers(cwd, r) for r in roots):
            return True
        start = next((i for i, a in enumerate(args) if a in ("-exec", "-execdir", "-ok")), None)
        if start is None or start + 1 >= len(args):
            return False
        name, *rest = [a for a in args[start + 1 :] if a not in ("\\;", ";", "+")]
        return any(self._command_changes(name, [r if a == "{}" else a for a in rest], False, cwd, []) for r in roots)

    def _edits_in_place(self, args: list[str], cwd: str) -> bool:
        if not any(re.match(r"-[nrEsuzpla0-9]*i|--in-place", a) for a in args):
            return False
        # The script is not a path: 's/eval/golden/' would look like one.
        scripts = {i + 1 for i, a in enumerate(args) if re.fullmatch(r"-[a-zA-Z]*[ef]|--expression|--file", a)}
        files = [a for i, a in enumerate(args) if i not in scripts and a and not a.startswith("-")]
        named = scripts or any(a.startswith(("--expression=", "--file=")) for a in args)
        return any(self._inside(cwd, f) for f in (files if named else files[1:]))


def _name(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def evaluate_command(root: Path, command: str, powershell: bool = False, cwd: str | None = None) -> str | None:
    if re.search(r"\bapprove\.py\b|scripts[\\/]+approve\b", command):
        return "Approving a spec is a human action (gate 1). Ask the user to run `python scripts/approve.py NNN` in a terminal."
    if re.search(r"--no-verify\b", command):
        return "Git hooks are not skipped. If a hook fails, fix the cause."
    if re.search(r"\bgit\s+push\b", command):
        if re.search(r"\s(-f|--force|--force-with-lease|--force-if-includes)\b|\s\+\S", command):
            return "No force pushes. If the branch diverged, tell the user."
        on_main = is_git_repo(root) and current_branch(root) == "main"
        if re.search(r"(\s|:)main\b", command) or on_main:
            return "main is only reached through a PR the user merges (gate 2). Push your spec/NNN-* branch and open the PR."
    blocked = next((b for b in config.BLOCKED_COMMANDS if b.pattern.search(command)), None)
    if blocked:
        return f"{blocked.reason} (constitution §10)"
    if _GoldenCheck(root).changes(command, powershell, _resolve("", cwd or root.as_posix())):
        return GOLDEN_REASON
    return None


def _main(payload: dict) -> None:
    command = (payload.get("tool_input") or {}).get("command", "")
    powershell = payload.get("tool_name") == "PowerShell"
    reason = evaluate_command(project_root(payload), command, powershell, payload.get("cwd"))
    if reason:
        deny_tool(reason)


if __name__ == "__main__":
    run_hook(_main)
