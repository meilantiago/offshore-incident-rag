"""Guards of the Claude Code hooks: approvals, git, generated files, the golden set and secrets."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, write
from guard_bash import GOLDEN_REASON, evaluate_command
from guard_edit import evaluate_edit
from secrets_scan import scan_secrets

SPEC_MD = "docs/specs/001-corpus-ingestion/spec.md"


@pytest.mark.parametrize(
    "command",
    [
        "python scripts/approve.py 001",
        "git commit --no-verify -m x",
        "git push --force origin spec/001-x",
        "git push origin main",
        "gh pr merge 3 --squash",
        "docker push ghcr.io/x/y",
        "git reset --hard HEAD~1",
    ],
)
def test_guard_bash_blocks(spec_root: Path, command: str) -> None:
    assert evaluate_command(spec_root, command) is not None


@pytest.mark.parametrize(
    "command",
    ["python scripts/check.py --all", "git push -u origin spec/001-corpus-ingestion", "git status"],
)
def test_guard_bash_allows(spec_root: Path, command: str) -> None:
    assert evaluate_command(spec_root, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "cp eval/candidates/q1.toml eval/golden/",
        "cp eval/candidates/q1.toml eval/golden/q1.toml 2>/dev/null",
        "cp -t eval/golden eval/candidates/q1.toml",
        "cp -r /tmp/golden eval/",
        "cp $(ls eval/candidates/*.toml) eval/golden/",
        "mv eval/candidates/q1.toml ./eval/golden/q1.toml",
        "mv eval/golden/q1.toml /tmp/",
        "rm eval/golden/q1.toml",
        "rm -rf eval",
        "rm eval/*/q1.toml",
        "echo x | tee -a eval/golden/q1.toml",
        "sed -i 's/a/b/' eval/golden/q1.toml",
        "sed -i.bak -e 's/a/b/' eval/golden/q1.toml",
        "echo x > eval/golden/q1.toml",
        "echo x>>'eval/golden/q1.toml'",
        "cat > eval/golden/q1.toml <<'EOF'\nid = \"q1\"\nEOF",
        "git mv eval/candidates/q1.toml eval/golden/q1.toml",
        "git rm --cached eval/golden/q1.toml",
        "git checkout main -- eval/golden",
        "git checkout HEAD~1 eval/golden/q1.toml",
        "git restore eval/golden/q1.toml",
        "git -C eval restore golden/q1.toml",
        r"rm eval\golden\q1.toml",
        r"cp q1.toml 'C:\repo dir\eval\golden\q1.toml'",
        r"cp q1.toml /c/repo\ dir/eval/golden/q1.toml",
        'cp q1.toml "$CLAUDE_PROJECT_DIR/eval/golden/"',
        "cd eval/golden && rm q1.toml",
        "cd eval && echo x > golden/q1.toml",
        "git status; # don't stop here\nrm eval/golden/q1.toml",
        "ls eval/golden/*.toml | xargs rm",
        "find eval/golden -name '*.toml' -delete",
        r"find eval/candidates -name '*.toml' -exec cp {} eval/golden/ \;",
        "bash -c 'rm eval/golden/q1.toml'",
        "if true; then rm eval/golden/q1.toml; fi",
        'powershell -Command "Remove-Item eval/golden/q1.toml"',
    ],
)
def test_guard_bash_blocks_changes_to_the_golden_set(spec_root: Path, command: str) -> None:
    assert evaluate_command(spec_root, command) == GOLDEN_REASON


@pytest.mark.parametrize(
    "command",
    [
        "cat eval/golden/q1.toml",
        "ls -la eval/golden/ 2>&1",
        "ls eval/golden > /tmp/list.txt",
        "grep -rn 'x > eval/golden/' docs eval/golden",
        "cat eval/golden/q1.toml | tee /tmp/q1.toml",
        "cp eval/golden/q1.toml /tmp/q1.toml",
        "cp -r eval/golden /tmp/",
        "sed -n '1,5p' eval/golden/q1.toml",
        "sed -i 's/eval/golden/' docs/notes.md",
        "find eval/golden -name '*.toml' -exec cat {} \\;",
        "git diff main...HEAD -- eval/golden/",
        "git log --oneline -- eval/golden",
        "git show main:eval/golden/q1.toml > /tmp/q1.toml",
        "git add eval/golden/q1.toml",
        "git commit -m 'data(004): rm eval/golden/q1.toml; cp x > eval/golden/y'",
        "git commit -m \"$(cat <<'EOF'\ndocs: agents don't\nrm eval/golden/q1.toml\nEOF\n)\"",
        "git checkout main",
        "offshore-rag eval check eval/golden",
        "offshore-rag eval check",
        "python -m pytest tests -q",
        "cd eval/golden && ls 2>&1",
        "rm eval/candidates/q1.toml",
        "rm -rf tests/eval/*",
        "mkdir -p eval/candidates",
        "echo x > eval/candidates/golden.toml",
    ],
)
def test_guard_bash_allows_reads_of_the_golden_set(spec_root: Path, command: str) -> None:
    assert evaluate_command(spec_root, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "Copy-Item eval/candidates/q1.toml eval/golden/",
        r"Copy-Item -Path eval\candidates\q1.toml -Destination eval\golden\ -Force",
        r"copy eval\candidates\q1.toml eval\golden",
        r"Move-Item -Destination 'eval\golden' -LiteralPath eval\candidates\q1.toml",
        r"Move-Item eval\golden\q1.toml C:\tmp",
        r'Remove-Item -Recurse -Force "eval\golden\"',
        "rm -r eval",
        "Remove-Item README.old, eval/golden/q1.toml",
        "'x' | Set-Content -Encoding utf8 -Path eval/golden/q1.toml",
        "Set-Content eval/golden/q1.toml 'x'",
        "Add-Content eval/golden/q1.toml 'x'",
        "Get-Content a.toml | Out-File -FilePath eval/golden/q1.toml -Encoding utf8",
        "@'\nid = \"it's\"\n'@ | Out-File eval/golden/q1.toml",
        "New-Item -ItemType File eval/golden/q1.toml",
        "New-Item -Path eval -Name golden -ItemType Directory",
        "'x' > eval/golden/q1.toml",
        r"Copy-Item a.toml 'C:\repo dir\eval\golden\a.toml'",
        r'Copy-Item a.toml "$env:CLAUDE_PROJECT_DIR\eval\golden"',
        "Set-Location eval/golden; Remove-Item q1.toml",
        "Get-ChildItem eval/golden -Filter *.toml | Remove-Item",
        "Get-ChildItem eval/golden | ForEach-Object { Remove-Item $_.FullName }",
        "if (Test-Path a) { Copy-Item a eval/golden/a }",
        "git mv eval/candidates/q1.toml eval/golden/",
        "git restore eval/golden",
    ],
)
def test_guard_bash_blocks_changes_to_the_golden_set_in_powershell(spec_root: Path, command: str) -> None:
    assert evaluate_command(spec_root, command, powershell=True) == GOLDEN_REASON


@pytest.mark.parametrize(
    "command",
    [
        r"Get-Content eval\golden\q1.toml",
        "Get-ChildItem eval/golden 2>$null",
        "Select-String -Path eval/golden/*.toml -Pattern 'x'",
        r"Copy-Item eval\golden\q1.toml C:\tmp\q1.toml",
        "Copy-Item -Recurse -Path eval/golden -Destination C:/tmp",
        "Get-ChildItem eval/golden | Copy-Item -Destination C:/tmp",
        "Get-Content eval/golden/q1.toml | Set-Content C:/tmp/q1.toml",
        "Set-Content C:/tmp/note.txt -Value 'eval/golden/q1.toml'",
        "Remove-Item eval/candidates/q1.toml",
        "git add eval/golden/q1.toml; git commit -m 'data(004): golden set'",
        "git commit -m @'\ndocs: x\n\nRemove-Item eval/golden/q1.toml\n'@",
        "offshore-rag eval check eval/golden",
    ],
)
def test_guard_bash_allows_reads_of_the_golden_set_in_powershell(spec_root: Path, command: str) -> None:
    assert evaluate_command(spec_root, command, powershell=True) is None


def test_guard_bash_resolves_paths_from_the_working_directory(spec_root: Path) -> None:
    golden = str(spec_root / "eval" / "golden")
    assert evaluate_command(spec_root, "rm q1.toml", cwd=golden) == GOLDEN_REASON
    assert evaluate_command(spec_root, "cp q1.toml ../candidates/", cwd=golden) is None
    worktree = str(spec_root / ".claude" / "worktrees" / "some-topic")
    assert evaluate_command(spec_root, "rm -rf eval", cwd=worktree) == GOLDEN_REASON
    assert evaluate_command(spec_root, "rm eval/*/q1.toml", cwd=worktree) == GOLDEN_REASON
    assert evaluate_command(spec_root, "rm -rf tests/eval", cwd=worktree) is None
    assert evaluate_command(spec_root, f'rm -rf "{(spec_root / "eval").as_posix()}"') == GOLDEN_REASON
    assert evaluate_command(spec_root, f"Remove-Item '{golden}/q1.toml'", powershell=True) == GOLDEN_REASON


def test_guard_bash_message_points_to_the_candidates() -> None:
    assert "A person curates" in GOLDEN_REASON
    assert "eval/candidates/" in GOLDEN_REASON


@pytest.mark.parametrize(
    ("tool", "command"),
    [("Bash", "cp q1.toml eval/golden/"), ("PowerShell", 'Remove-Item "eval\\golden\\"')],
)
def test_guard_bash_hook_denies_golden_set_changes_in_both_shells(spec_root: Path, tool: str, command: str) -> None:
    payload = json.dumps({"cwd": str(spec_root), "tool_name": tool, "tool_input": {"command": command}})
    r = subprocess.run(
        [sys.executable, str(REPO / ".claude/hooks/guard_bash.py")],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    output = json.loads(r.stdout)["hookSpecificOutput"]
    assert (output["permissionDecision"], output["permissionDecisionReason"]) == ("deny", GOLDEN_REASON)


def test_guard_edit_blocks_env_and_generated_files(spec_root: Path) -> None:
    assert evaluate_edit(spec_root, "Write", {"file_path": str(spec_root / ".env"), "content": "X=1"})
    assert evaluate_edit(spec_root, "Write", {"file_path": str(spec_root / ".env.example"), "content": "X="}) is None
    assert evaluate_edit(spec_root, "Write", {"file_path": str(spec_root / "docs/specs/STATUS.md"), "content": ""})


def test_guard_edit_blocks_the_golden_set_but_not_candidates(spec_root: Path) -> None:
    golden = {"file_path": str(spec_root / "eval/golden/questions.jsonl"), "content": "{}"}
    candidate = {"file_path": str(spec_root / "eval/candidates/questions.jsonl"), "content": "{}"}
    assert evaluate_edit(spec_root, "Write", golden)
    assert evaluate_edit(spec_root, "Write", candidate) is None


def test_guard_edit_blocks_self_approval(spec_root: Path) -> None:
    edit = {"file_path": str(spec_root / SPEC_MD), "old_string": "status: draft", "new_string": "status: approved"}
    assert evaluate_edit(spec_root, "Edit", edit)
    benign = {"file_path": str(spec_root / SPEC_MD), "old_string": "Reports are scattered.", "new_string": "Spread."}
    assert evaluate_edit(spec_root, "Edit", benign) is None


def test_guard_bash_hook_emits_a_deny_decision(spec_root: Path) -> None:
    payload = json.dumps({"cwd": str(spec_root), "tool_input": {"command": "python scripts/approve.py 001"}})
    r = subprocess.run(
        [sys.executable, str(REPO / ".claude/hooks/guard_bash.py")],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_secrets_scan_finds_keys_and_honors_allow(spec_root: Path) -> None:
    fake = "gh" + "p_" + "a" * 36
    write(spec_root, "src/leak.py", f'TOKEN = "{fake}"\n')
    write(spec_root, "src/ok.py", f'TOKEN = "{fake}"  # secrets-scan:allow\n')
    findings = scan_secrets(spec_root)
    assert findings == ["src/leak.py:1: possible GitHub token"]
