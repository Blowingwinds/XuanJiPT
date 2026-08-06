# GitHub Code-Only Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish the current application changes without committing the locally generated Kali package bundle, then record the synchronization in `PROGRESS.md`.

**Architecture:** Keep Docker build definitions, supply-chain validation code, policies, runtime inventories, tests, and documentation in Git. Keep `docker/tools/kali-package-bundle/` as a local ignored build input so its `.deb` packages and APT indexes never enter the GitHub commit graph.

**Tech Stack:** Git, PowerShell, Python 3.11, pytest

## Global Constraints

- Do not start or contact the target virtual machine.
- Do not delete the local Kali package bundle from the working tree.
- Do not bypass GitHub secret scanning.
- Preserve the remote base commit `72a09fc` and the earlier local code commit `ceebfb6`.
- Keep production execution disabled.

---

### Task 1: Exclude The Local Kali Bundle

**Files:**
- Modify: `.gitignore`
- Keep locally, remove from Git tracking: `docker/tools/kali-package-bundle/`

**Interfaces:**
- Consumes: the local bundle used by `Dockerfile.kali.local`
- Produces: a Git tree with no Kali package payload or APT index blobs

- [ ] **Step 1: Add the exact ignore rule**

```gitignore
# Generated local Kali package bundle; retained locally for offline Docker builds.
/docker/tools/kali-package-bundle/
```

- [ ] **Step 2: Remove the bundle only from the Git index**

```powershell
git rm --cached -r -- docker/tools/kali-package-bundle
```

Expected: tracked bundle entries are staged as deleted while all local files remain present.

- [ ] **Step 3: Amend the unpushed integration commit**

```powershell
git add .gitignore docs/superpowers/plans/2026-08-06-github-code-only-sync.md
git commit --amend --no-edit
```

- [ ] **Step 4: Verify the amended commit**

```powershell
git status --short --branch
git ls-tree -r --name-only HEAD -- docker/tools/kali-package-bundle
git check-ignore -v docker/tools/kali-package-bundle/bundle.json
git diff --cached --check
```

Expected: the worktree is clean, the tree query is empty, and the local bundle is ignored.

### Task 2: Publish The Code Commit

**Files:**
- No file changes

**Interfaces:**
- Consumes: the amended code-only integration commit
- Produces: `origin/codex/flow-p0-realtime-overhaul` at that commit

- [ ] **Step 1: Verify the outgoing object list and file sizes**

```powershell
git diff --name-status origin/codex/flow-p0-realtime-overhaul..HEAD
git ls-tree -r -l HEAD
git diff --check origin/codex/flow-p0-realtime-overhaul..HEAD
```

Expected: no `docker/tools/kali-package-bundle/` paths and no oversized image payloads.

- [ ] **Step 2: Push the branch**

```powershell
git push origin codex/flow-p0-realtime-overhaul
```

- [ ] **Step 3: Verify the remote ref**

```powershell
git ls-remote origin refs/heads/codex/flow-p0-realtime-overhaul
```

Expected: the remote object ID equals local `HEAD`.

### Task 3: Record And Publish Progress

**Files:**
- Modify: `PROGRESS.md`

**Interfaces:**
- Consumes: the verified GitHub commit ID and validation evidence
- Produces: a final progress commit on the same remote branch

- [ ] **Step 1: Add a dated synchronization checkpoint**

Record the code-only scope, excluded local bundle, first remote commit ID, ignored runtime outputs and secrets, validation results, and continued production-disabled state.

- [ ] **Step 2: Validate and commit the progress record**

```powershell
git diff --check
git add PROGRESS.md
git commit -m "Record GitHub workspace synchronization"
```

- [ ] **Step 3: Push and verify final state**

```powershell
git push origin codex/flow-p0-realtime-overhaul
git status --short --branch
git log -3 --oneline --decorate
git ls-remote origin refs/heads/codex/flow-p0-realtime-overhaul
```

Expected: the working tree is clean and the remote ref equals the final progress commit.
