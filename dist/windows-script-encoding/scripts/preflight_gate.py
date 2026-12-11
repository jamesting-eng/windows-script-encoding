#!/usr/bin/env python3
"""Pre-flight gate: turn the ledger from an after-the-fact encyclopedia into
a before-the-action checklist. Pure stdlib, ASCII only.

Usage:
  python preflight_gate.py --show <scenario>          # print the short checklist
  python preflight_gate.py --begin code --target <dir> --out <artifact> [--guards a,b,c]  # BEFORE first edit
  python high_risk_guards.py <guard> <file> --evidence <evidence>  # run each committed guard
  python preflight_gate.py --verify <artifact> [--evidence <evidence>]  # at sign-off
  python preflight_gate.py --check <path> [--json]    # run machine checks on a target
  python preflight_gate.py --self-test                # prove the checks can fail

Scenarios: code, docs, release, skill
"""
import argparse
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

SCENARIOS = {
    "code": [
        "Symptom-to-fix table read for the task's error class (not from memory)",
        "Shared predicate / flag: grep the whole repo by MEANING; update every assertion",
        "Atoms first: no two visible representations of one state left half-edited",
        "Before substituting a token into an expression, diff the built artifact",
        "Guard just added: break it on purpose, watch it go red, restore it",
        "Testid contract: grep each testid in the test against the live component",
        "Editing generated/big TS or removing a block: run tsc immediately after",
        "Snapshot/version values: enumerate ALL representations before bumping",
        "Machine guard: run high_risk_guards.py --list, then the matching guard on the action's surface BEFORE acting",
        "BEGIN artifact written BEFORE the first edit: preflight_gate.py --begin code --target <dir> --out <artifact> [--guards a,b,c]",
        "imports guard run on every new maintenance script BEFORE it stages any write",
        "cmd-text guard run on every command text BEFORE invoking it (banned literal -> script file)",
        "dist-files guard run on every package BEFORE zipping (runtime data present, no pyc)",
        "Run each committed guard with --evidence <file>; a BEGIN promise with no passing evidence is not sign-off",
        "After a core-logic change: behaviour-level dry-run with synthetic input, not just a string gate",
        "Recurrence: a trap caught twice is a prevention failure - log --hit and promote it to a machine guard",
        "At sign-off: preflight_gate.py --verify <artifact> --evidence <file>, then report the promise-vs-delivery gap",
    ],
    "docs": [
        "Truth source named (which of several homes is authoritative)",
        "Structure rebuilt from final state - no end-of-file 'supplement chapter'",
        "State counts: title, index, chapter tallies all changed together",
        "Old identifiers grepped to ZERO (new marker present is not proof)",
        "Trailing marker replaced without carrying the old marker into new text",
        "Read back first+last lines and line count (whitespace is payload)",
        "Redaction: platform names kept, private domains/ids/accounts scrubbed",
        "Cross-language docs: chapters, AC ids, testids, diagram count aligned",
    ],
    "release": [
        "Deploy target read from binding file; all fields compared to allowlist",
        "Source operand explicit - never omit and publish the repository",
        "Version aligned in EVERY place (manifest/SKILL/package/zip/live)",
        "Released bundle hashes compared byte-for-byte on every host",
        "Neighbours verified untouched; both domains shipped if both are used",
        "Runtime mode verified (node vs static) on re-publish",
        "Post-deploy runtime probe (console errors + #root rendered), not status only",
        "After a rejected feature: its integration test deleted in the same change",
    ],
    "skill": [
        "Frontmatter parsed with yaml.safe_load; every list item is a str",
        "No ASCII colon-space in an unquoted scalar; long text uses block scalar",
        "read_when / tags rebuilt from ONE canonical table in both copies",
        "Version bumped in every place (both SKILL.md, both manifest, package.py)",
        "Release history and entry ids identical in both copies (gate 5)",
        "De-identification map enforced; platform names allowed by role",
        "Package verified by reading the zip bytes, not the source tree",
        "Self-test drives the gates red on purpose before trusting them",
    ],
}

# Guards that MUST have been run before a code task is allowed to sign off.
# Kept here so --begin can record the exact set the task committed to.
SCENARIO_GUARDS = {
    "code": ["imports", "cmd-text", "dist-files", "recurrence"],
    "docs": ["recurrence"],
    "release": ["dist-files", "recurrence"],
    "skill": ["dist-files", "recurrence"],
}


def show(scenario):
    items = SCENARIOS.get(scenario)
    if not items:
        print("unknown scenario: " + scenario + " (code|docs|release|skill)")
        return 2
    print("PREFLIGHT - " + scenario.upper() + " - read BEFORE acting")
    for i, item in enumerate(items, 1):
        print("  %d. %s" % (i, item))
    print("Machine checks: python preflight_gate.py --check <target>")
    return 0


def _read(path):
    try:
        return io.open(path, encoding="utf-8").read()
    except Exception as exc:
        return ""


def check(target):
    """Cheap structural checks that catch the recurring pre-action misses."""
    results = []

    def add(name, ok, detail):
        results.append({"name": name, "ok": bool(ok), "detail": detail})

    target = Path(target)
    if not target.exists():
        add("target_exists", False, "not found: " + str(target))
        return results

    if target.is_dir():
        md = list(target.rglob("*.md"))
        py = list(target.rglob("*.py"))
        ts = list(target.rglob("*.ts")) + list(target.rglob("*.tsx"))
    else:
        md = [target] if target.suffix == ".md" else []
        py = [target] if target.suffix == ".py" else []
        ts = [target] if target.suffix in (".ts", ".tsx") else []

    # YAML scalar colon-space trap (entry 38): only flag unquoted summary lines.
    colon_hits = []
    for p in md:
        for n, line in enumerate(_read(p).splitlines(), 1):
            if re.match(r"^(summary|description|name|slug):\s+", line):
                rest = line.split(":", 1)[1]
                if ": " in rest and not rest.lstrip().startswith(("|", ">", "'", '"')):
                    colon_hits.append("%s:%d" % (p.name, n))
    add("yaml_scalar_colon_space", not colon_hits, ", ".join(colon_hits) or "none")

    # Zombie test: testid referenced in a test but absent in sibling components.
    zombies = []
    for t in target.rglob("*test.tsx") if target.is_dir() else []:
        text = _read(t)
        ids = set(re.findall(r'getByTestId\([\'"]([^\'"]+)[\'"]\)', text))
        if not ids:
            continue
        sibs = [p for p in t.parent.glob("*.tsx") if "test" not in p.name]
        corpus = "\n".join(_read(p) for p in sibs)
        for tid in ids:
            if tid not in corpus:
                zombies.append("%s:%s" % (t.name, tid))
    add("zombie_testids", not zombies, ", ".join(zombies[:8]) or "none")

    # Version representations (118): every 1.x.y string in one tree should agree.
    versions = {}
    for p in md + py:
        for m in re.findall(r'(\d+\.\d+\.\d+)', _read(p)):
            versions[m] = versions.get(m, 0) + 1
    if len(versions) > 1:
        top = sorted(versions.items(), key=lambda kv: -kv[1])[:4]
        add("version_agreement", False, str(top))
    else:
        add("version_agreement", True, str(list(versions)[0]) if versions else "none")

    # Deliberately NOT a machine check: terminal-state co-render (SKILL.md D7).
    # A word-level scan cannot tell a CSS token (text-success-hover) or a normal
    # step hint ("verify your email first") from a genuine success/flow conflict.
    # Two attempts both produced false positives on a clean project, which is
    # exactly the "gate that cries wolf" failure described in the ledger.
    # This one stays a human checklist item, not an automated red light.

    return results


def begin(scenario, target, out, guards=None):
    """Write the task-start artifact. No artifact means the card was never applied.

    --guards lets a task commit to the guards relevant to ITS target instead of
    the whole scenario pool; that keeps verification strict without forcing
    every task to run every guard (which would just be a heavier rubber stamp).
    """
    if scenario not in SCENARIOS:
        print("unknown scenario: " + scenario)
        return 2
    path = Path(target)
    if not path.exists():
        print("target not found: " + str(path))
        return 2
    chosen = [g.strip() for g in guards.split(",") if g.strip()] if guards \
        else list(SCENARIO_GUARDS.get(scenario, []))
    artifact = {
        "scenario": scenario,
        "target": str(path.resolve()),
        "started_at": int(time.time()),
        "card": SCENARIOS[scenario],
        "guards": chosen,
        "tool": "preflight_gate.py",
    }
    with io.open(out, "w", encoding="utf-8") as fh:
        json.dump(artifact, fh, indent=2, sort_keys=True)
    print("PREFLIGHT BEGUN: " + out + " (scenario=" + scenario +
          ", guards=" + ",".join(chosen) + ")")
    return 0


def verify_artifact(artifact_path, target=None, evidence=None):
    """A BEGIN artifact is only a promise; VERIFY needs proof the guards ran.

    The artifact records the committed guards. Each guard writes one JSONL line
    to the evidence file via `high_risk_guards.py ... --evidence <file>` when it
    passes. Sign-off fails when a committed guard has no ok=true evidence, so
    the mechanism cannot be satisfied by writing the artifact alone.
    """
    findings = []
    try:
        data = json.loads(_read(artifact_path))
    except Exception as exc:
        return _result(False, ["artifact is not valid JSON (%s)" % type(exc).__name__])
    if data.get("scenario") not in SCENARIOS:
        findings.append("artifact scenario is missing or unknown")
    if not data.get("started_at"):
        findings.append("artifact has no started_at timestamp")
    path = Path(target) if target else Path(str(data.get("target", "")))
    if not path.exists():
        findings.append("artifact target no longer exists: " + str(path))

    committed = data.get("guards", [])
    if committed and not evidence:
        findings.append("committed guards %s but no --evidence file supplied" % ",".join(committed))
        return _result(False, findings)
    proved = {}
    if evidence:
        if not os.path.exists(evidence):
            findings.append("evidence file not found: " + evidence)
        else:
            for line in _read(evidence).splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    findings.append("evidence line is not valid JSON")
                    continue
                g = rec.get("guard")
                if g and rec.get("ok"):
                    proved[g] = True
    for g in committed:
        if not proved.get(g):
            findings.append("no passing evidence for committed guard: " + g)
    return _result(not findings, findings)


def _result(ok, findings):
    return {"ok": bool(ok), "findings": findings}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", choices=sorted(SCENARIOS))
    ap.add_argument("--check")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--begin", choices=sorted(SCENARIOS),
                    help="write the task-start artifact BEFORE the first edit")
    ap.add_argument("--target", help="target path for --begin/--verify")
    ap.add_argument("--out", help="artifact path for --begin")
    ap.add_argument("--guards", help="comma-separated guards this task commits to (default: scenario pool)")
    ap.add_argument("--verify", help="verify a task-start artifact at sign-off")
    ap.add_argument("--evidence", help="JSONL of passed guard runs, for --verify")
    args = ap.parse_args()

    if args.show:
        return show(args.show)

    if args.self_test:
        facts = [
            ("all four scenarios exist", len(SCENARIOS) == 4),
            ("code list non-empty", len(SCENARIOS["code"]) >= 5),
            ("docs list non-empty", len(SCENARIOS["docs"]) >= 5),
            ("release list non-empty", len(SCENARIOS["release"]) >= 5),
            ("skill list non-empty", len(SCENARIOS["skill"]) >= 5),
            ("code card names the machine guard", any("high_risk_guards" in s for s in SCENARIOS["code"])),
            ("code card names recurrence promotion", any("recurrence" in s.lower() or "Recurrence" in s for s in SCENARIOS["code"])),
            ("code card names --begin", any("--begin" in s for s in SCENARIOS["code"])),
            ("code card names --verify", any("--verify" in s for s in SCENARIOS["code"])),
            ("code card names behaviour proof", any("behaviour" in s.lower() for s in SCENARIOS["code"])),
        ]
        d = tempfile.mkdtemp(prefix="pfg-selftest-")
        good_art = os.path.join(d, "good.json")
        bad_art = os.path.join(d, "bad.json")
        ev = os.path.join(d, "evidence.jsonl")
        begin("code", d, good_art, "imports,cmd-text")
        # BEGIN alone is only a promise: no evidence must fail verification.
        facts.append(("begin artifact alone is RED (no evidence)",
                      not verify_artifact(good_art, d)["ok"]))
        with io.open(ev, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": true, "ts": 1}\n')
            fh.write('{"guard": "cmd-text", "ok": true, "ts": 2}\n')
        facts.append(("verifies green with all committed guards proved",
                      verify_artifact(good_art, d, ev)["ok"]))
        with io.open(ev, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": true, "ts": 1}\n')
        facts.append(("verifies RED when one committed guard has no evidence",
                      not verify_artifact(good_art, d, ev)["ok"]))
        with io.open(ev, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": false, "ts": 1}\n')
            fh.write('{"guard": "cmd-text", "ok": true, "ts": 2}\n')
        facts.append(("verifies RED when a guard ran but failed",
                      not verify_artifact(good_art, d, ev)["ok"]))
        with io.open(bad_art, "w", encoding="utf-8") as fh:
            fh.write('{"scenario": "nonsense", "started_at": 1}')
        facts.append(("begin artifact verifies red on bad scenario", not verify_artifact(bad_art, d)["ok"]))
        ok = all(v for _, v in facts)
        for name, v in facts:
            print(("  [OK] " if v else "  [FAIL] ") + name)
        return 0 if ok else 1

    if args.begin:
        if not args.out:
            print("--begin requires --out <artifact>")
            return 2
        return begin(args.begin, args.target or ".", args.out, args.guards)

    if args.verify:
        res = verify_artifact(args.verify, args.target, args.evidence)
        for f in res["findings"]:
            print("  " + f)
        print("PREFLIGHT VERIFY: " + ("OK" if res["ok"] else "FAIL"))
        return 0 if res["ok"] else 1

    if args.check:
        res = check(args.check)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for r in res:
                print(("  [OK] " if r["ok"] else "  [FAIL] ") + r["name"] + " - " + r["detail"])
        return 0 if all(r["ok"] for r in res) else 1

    print("use --show <scenario> | --begin code --target <dir> --out <artifact> | --verify <artifact> | --check <path> | --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())
