---
name: verify
description: Prove that a change to this repo works before calling it done. Runs all four test suites, loads the Move Signal page in the real app, checks the CATALAN archive for missing days, and checks that the change reaches the branch that runs it. Use after any code change here, before committing or opening a pull request, and whenever asked whether something works, is finished or is safe to merge.
---

# Verify

Run these four checks from the repo root. They exist because changes here have looked finished when they were not. A fix for weekend filings was committed in August 2026 but never reached the branch GitHub reads its schedule from, and every weekend's filings were lost for two months.

## 1. Tests

```bash
npm test
python3 -m pytest quant_engine/tests/ -q
python3 -m pytest catalan/tests/ -q
python3 -m pytest move_signal/tests/ -q
```

If packages are missing, install them the way `.github/workflows/ci.yml` does for that suite.

## 2. The Move Signal page

```bash
python3 .claude/skills/verify/scripts/move_signal_page.py
```

This starts the app on a spare port with a throwaway database of sample data and loads the page in headless Chrome. It never uses the live database. If it passes, open the screenshot it names and look at it: the script checks that the text is on the page, not that the page looks right.

Exit code 2 means there was no Chrome to load it with. Report that as not run, and don't install a browser for it.

## 3. The CATALAN archive

The collector commits one file per calendar day to `r2-nifty500-gate`, so check that branch, not the older copy on `main`:

```bash
git fetch -q origin r2-nifty500-gate
tmp=$(mktemp -d); git archive FETCH_HEAD catalan | tar -x -C "$tmp"
(cd "$tmp" && python3 -m catalan.data.archive --missing); echo "exit code $?"; rm -rf "$tmp"
```

It prints "no missing days", or one date per missing day. Anything else, such as a usage error or a missing package, means the check did not run. Report a missing day as a failure even if this change did not cause it, because the study cannot afford to lose one quietly.

## 4. The branch that runs it

Skip this if the change touches nothing that runs on a schedule.

GitHub reads schedules in `.github/workflows/` from `main` only. The CATALAN job then checks out `r2-nifty500-gate` and runs the code there. Every other job runs the code on `main`, and the Move Signal jobs import parts of `catalan/` from it. So a schedule change has to reach `main`, a change to the CATALAN pipeline has to reach `r2-nifty500-gate`, and `catalan/` code that both use has to reach both. Check with `git branch -r --contains <commit>`, and say so if it has not landed there yet.

## Report

Give one line per check: passed, failed or not run, with the count or message that shows it. A check that could not run is "not run", never "passed".

Fix what this change broke and run that check again. Report anything else and leave it alone.
