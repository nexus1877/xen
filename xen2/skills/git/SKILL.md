---
name: git
description: Everyday git, and how to undo almost anything without losing work.
when_to_use: Committing, branching, resolving conflicts, undoing a change, or pushing to GitHub.
tags: [git, github, version-control]
---

# Git

## The everyday loop

```bash
git status                 # always first: what is staged, what is not
git diff                   # unstaged changes
git diff --staged          # what the commit will contain
git add -A                 # or `git add path/to/file`
git commit -m "Add search CLI and its test"
git push
```

One commit, one reason. The message says what changed and why, in the imperative:
"Fix CSV header key in search", not "update" and not "fixes".

Before any commit: `git status` and `git diff --staged`. Committing a key,
a `.env`, or a 400 MB model file is the mistake people make once.

## `.gitignore` before the first commit

```gitignore
__pycache__/
*.pyc
.venv/
.env
node_modules/
*.sqlite
*.gguf
.xen/
```

A file already committed is not ignored by adding it to `.gitignore`:
`git rm --cached path` stops tracking it, then commit.

## Undo, by situation

| Situation | Command | What it does |
| --- | --- | --- |
| Discard changes in one file | `git restore path` | file goes back to the last commit |
| Unstage, keep the edits | `git restore --staged path` | moves it out of the index |
| Amend the last commit message | `git commit --amend` | rewrites the last commit |
| Undo the last commit, keep changes | `git reset --soft HEAD~1` | commit gone, files staged |
| Undo the last commit, keep files unstaged | `git reset HEAD~1` | commit gone, files as edits |
| Undo a commit already pushed | `git revert <sha>` | makes a new commit that reverses it |
| Find a lost commit | `git reflog` then `git reset --hard <sha>` | reflog is your safety net |
| Throw away everything local | `git reset --hard origin/main` | destructive, be sure |

`git reset --hard` and `git push --force` destroy work that is not committed
and not on the remote. Ask before either one.

## Branches

```bash
git switch -c feature/search        # create and switch
git switch main                     # go back
git merge feature/search            # merge into current branch
git rebase main                     # replay this branch on top of main
git branch -d feature/search        # delete after merge
```

Rebase rewrites history: fine on a branch nobody else has, wrong on `main`.
Merge is always safe.

## Conflicts

```bash
git status                  # lists both-modified files
```

Open the file, find `<<<<<<<`, `=======`, `>>>>>>>`. Keep the right lines, delete
the markers, then:

```bash
git add path/to/file
git commit                  # or `git rebase --continue`
```

If it goes wrong mid-rebase: `git rebase --abort` puts everything back.

## GitHub without the website

```bash
gh repo create name --public --source=. --push     # if gh is installed
gh repo view --web
```

With the REST API and a token:

```bash
curl -s -H "Authorization: Bearer $GITHUB_TOKEN" \
  https://api.github.com/user/repos \
  -d '{"name":"my-repo","private":false}'
```

Deleting a repository needs `delete_repo` scope and GitHub asks for an emailed
code. That is a human step; do not try to automate around it.

## Working with someone else's repo

```bash
git clone https://github.com/user/repo.git
git remote -v
git pull --rebase           # keep history linear on a shared branch
```

Never commit to a repo you do not own without a fork or a branch plus a pull
request. Never push a token into a remote URL: `git remote set-url` it out if it
happens, then rotate the token.

## Checklist

- [ ] `git status` clean or intentionally staged.
- [ ] No secret, no binary, no `.env` in the diff.
- [ ] Commit message says what and why.
- [ ] `git log --oneline -5` looks like something a person would read.
