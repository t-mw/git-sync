#!/usr/bin/env python3

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path


USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
BOLD = "\033[1m" if USE_COLOR else ""
DIM = "\033[2m" if USE_COLOR else ""
YELLOW = "\033[33m" if USE_COLOR else ""
MAGENTA = "\033[35m" if USE_COLOR else ""
CYAN = "\033[36m" if USE_COLOR else ""
RESET = "\033[0m" if USE_COLOR else ""


def ask(message):
    if sys.stdin.isatty():
        return input(message).strip()

    # Read from the controlling terminal so prompts still work if stdin is piped.
    # Open read/write streams separately: some terminal devices are not seekable and
    # fail when Python opens them as an updating text stream ("r+").
    try:
        with open("/dev/tty", "w") as tty_out, open("/dev/tty", "r") as tty_in:
            tty_out.write(message)
            tty_out.flush()
            return tty_in.readline().strip()
    except OSError as error:
        raise RuntimeError(f"cannot prompt without a controlling terminal: {error}") from error


def confirm(prompt_text, default_answer):
    if default_answer == "yes":
        choices = "[Y/n]"
    elif default_answer == "no":
        choices = "[y/N]"
    else:
        raise ValueError(f"invalid default answer: {default_answer}")

    while True:
        answer = ask(f"{prompt_text} {choices} ")
        if answer == "":
            return default_answer == "yes"
        if answer in ("Y", "y"):
            return True
        if answer in ("N", "n"):
            return False
        with open("/dev/tty", "w") as tty:
            tty.write(f"{YELLOW}Please answer y or n.{RESET}\n")


def run_git(args, cwd, *, check=True, capture=True):
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and result.returncode != 0:
        stderr = result.stderr.strip() if result.stderr else ""
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {stderr}")
    return result


def git_ok(args, cwd):
    return run_git(args, cwd, check=False).returncode == 0


def push_git(args, repo_dir):
    result = run_git(["push", *args], repo_dir, check=False, capture=False)
    if result.returncode == 0:
        return True

    print(
        f"{YELLOW}Warning:{RESET} git push {' '.join(args)} failed in "
        f"{CYAN}{repo_dir}{RESET}; continuing",
        file=sys.stderr,
    )
    return False


def status_paths(repo_dir):
    # Use NUL-delimited porcelain output so filenames with spaces/newlines parse safely.
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z"],
        cwd=repo_dir,
        check=True,
        stdout=subprocess.PIPE,
    )
    entries = result.stdout.split(b"\0")
    paths = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue

        status = entry[:2].decode("ascii", errors="replace")
        path = entry[3:].decode("utf-8", errors="surrogateescape")
        if status[0] in ("R", "C"):
            # In -z porcelain output, renamed/copied entries include the original
            # path as the next NUL-delimited field. The new path is the one to stat.
            i += 1

        if "D" not in status:
            paths.append(path)

    return paths


def latest_change_date(repo_dir, paths):
    latest_timestamp = None
    for path in paths:
        try:
            timestamp = (repo_dir / path).stat().st_mtime
        except OSError:
            continue
        if latest_timestamp is None or timestamp > latest_timestamp:
            latest_timestamp = timestamp

    if latest_timestamp is None:
        return ""
    return datetime.fromtimestamp(latest_timestamp).strftime("%Y-%m-%d")


def find_git_dirs(parent_dir, excluded_dirs):
    # The tool lives inside one repo and scans its parent for sibling repos.
    for root, dirs, _files in os.walk(parent_dir, followlinks=True):
        if Path(root) == parent_dir:
            dirs[:] = [d for d in dirs if d not in excluded_dirs]
        if ".git" in dirs:
            yield Path(root) / ".git"
            # Do not descend into Git internals after finding a repository root.
            dirs.remove(".git")


def push_branch_if_needed(repo_dir, remote, branch, auto_yes):
    remote_branch_exists = git_ok(["show-ref", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"], repo_dir)
    if not remote_branch_exists:
        if confirm(
            f"{YELLOW}Remote{RESET} {MAGENTA}{remote}{RESET} has no "
            f"{BOLD}{branch}{RESET} branch. {BOLD}Push and create it?{RESET}",
            "no",
        ):
            return push_git([remote, branch], repo_dir), True

        print(f"{DIM}Skipping push to {MAGENTA}{remote}/{branch}{RESET}")
        return False, True

    ahead = int(run_git(["rev-list", "--count", f"{remote}/{branch}..{branch}"], repo_dir).stdout.strip())
    if ahead == 0:
        return False, False

    print(
        f"{BOLD}{branch}{RESET} at {CYAN}{repo_dir}{RESET} is "
        f"{BOLD}{ahead}{RESET} commit(s) ahead of {MAGENTA}{remote}/{branch}{RESET}"
    )
    push_prompt = f"{BOLD}Push changes to{RESET} {MAGENTA}{remote}/{branch}{RESET}?"
    if auto_yes:
        print(f"{push_prompt} {DIM}(auto-yes){RESET}")
        return push_git([remote, branch], repo_dir), True
    if confirm(push_prompt, "yes"):
        return push_git([remote, branch], repo_dir), True

    print(f"{DIM}Skipping push to {MAGENTA}{remote}/{branch}{RESET}")
    return False, True


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog=Path(argv[0]).name,
        description="Checks sibling repositories for commits that need to be pushed.",
    )
    parser.add_argument(
        "--remote",
        action="append",
        default=[],
        dest="selected_remotes",
        metavar="REMOTE",
        help="Only check this remote. Can be repeated.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        dest="excluded_dirs",
        metavar="DIR",
        help="Skip this directory in the parent directory. Can be repeated.",
    )
    parser.add_argument(
        "--tags",
        action="store_true",
        help="With --remote, push tags after a branch is pushed to that remote.",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Push branches that are ahead without asking. Creating missing remote branches still prompts.",
    )
    args = parser.parse_args(argv[1:])
    if args.tags and not args.selected_remotes:
        parser.error("--tags requires at least one --remote")
    return args


def main(argv):
    args = parse_args(argv)

    script_dir = Path(__file__).resolve().parent
    parent_dir = script_dir.parent

    repos_with_skipped_remotes = []
    repos_with_unstaged_changes = []

    for git_dir in find_git_dirs(parent_dir, set(args.excluded_dirs)):
        repo_dir = git_dir.parent
        print(f"Checking {CYAN}{repo_dir}{RESET}")

        paths = status_paths(repo_dir)
        if paths:
            repos_with_unstaged_changes.append((repo_dir, latest_change_date(repo_dir, paths)))

        if git_ok(["show-ref", "--verify", "--quiet", "refs/heads/main"], repo_dir):
            branch = "main"
        elif git_ok(["show-ref", "--verify", "--quiet", "refs/heads/master"], repo_dir):
            branch = "master"
        else:
            print(
                f"{YELLOW}Warning:{RESET} neither {BOLD}main{RESET} nor "
                f"{BOLD}master{RESET} branch found in {CYAN}{repo_dir}{RESET}"
            )
            continue

        remotes_output = run_git(["remote"], repo_dir).stdout
        remotes = [line for line in remotes_output.splitlines() if line]

        prompted_to_push = False
        for remote in remotes:
            if args.selected_remotes and remote not in args.selected_remotes:
                repos_with_skipped_remotes.append((repo_dir, remote))
                continue

            pushed_branch, prompted = push_branch_if_needed(repo_dir, remote, branch, args.yes)
            prompted_to_push = prompted_to_push or prompted
            if args.tags and pushed_branch and run_git(["tag", "--list"], repo_dir).stdout.strip():
                push_git(["--tags", remote], repo_dir)

        if prompted_to_push:
            for remote in args.selected_remotes:
                if remote not in remotes:
                    print(
                        f"{YELLOW}Warning:{RESET} remote {MAGENTA}{remote}{RESET} "
                        f"is not configured in {CYAN}{repo_dir}{RESET}"
                    )

    if repos_with_unstaged_changes:
        print()
        print(f"{BOLD}{YELLOW}Repositories with unstaged changes:{RESET}")
        for repo_path, latest_date in repos_with_unstaged_changes:
            if latest_date:
                print(f"  {YELLOW}-{RESET} {CYAN}{repo_path}{RESET} {DIM}(latest change: {latest_date}){RESET}")
            else:
                print(f"  {YELLOW}-{RESET} {CYAN}{repo_path}{RESET} {DIM}(no date available){RESET}")

    if repos_with_skipped_remotes:
        print()
        print(f"{BOLD}{YELLOW}Remotes skipped by --remote:{RESET}")
        for repo_path, remote in repos_with_skipped_remotes:
            print(f"  {YELLOW}-{RESET} {CYAN}{repo_path}{RESET} {DIM}->{RESET} {MAGENTA}{remote}{RESET}")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except BrokenPipeError:
        raise SystemExit(1)
    except RuntimeError as error:
        print(f"{YELLOW}Error:{RESET} {error}", file=sys.stderr)
        raise SystemExit(1)
