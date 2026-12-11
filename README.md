# git-sync

Checks each repository in the parent directory for changes that need to be pushed to remotes.

## Options

```bash
./run.py --remote origin --tags
```

Use `--remote REMOTE` to check only specific remotes. The flag can be repeated, and skipped remotes are printed at the end.

Use `--exclude DIR` to skip a directory in the parent directory. The flag can be repeated.

Use `--tags` with `--remote` to push tags after a branch is pushed to that remote.

Use `-y` / `--yes` to push branches that are ahead of a remote without asking. 
