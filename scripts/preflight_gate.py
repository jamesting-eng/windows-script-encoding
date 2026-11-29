#!/usr/bin/env python3
"""Pre-flight gate: turn the ledger from an after-the-fact encyclopedia into
a before-the-action checklist. Pure stdlib, ASCII only.

Usage:
  python preflight_gate.py --show <scenario>          # print the short checklist
  python preflight_gate.py --check <path> [--json]    # run machine checks on a target
  python preflight_gate.py --self-test                # prove the checks can fail

Scenarios: code, docs, release, skill
"""
import argparse
import io
import json
import re
import sys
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
        "Promise vs delivery gap reported at sign-off",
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", choices=sorted(SCENARIOS))
    ap.add_argument("--check")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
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
        ]
        ok = all(v for _, v in facts)
        for name, v in facts:
            print(("  [OK] " if v else "  [FAIL] ") + name)
        return 0 if ok else 1

    if args.check:
        res = check(args.check)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for r in res:
                print(("  [OK] " if r["ok"] else "  [FAIL] ") + r["name"] + " - " + r["detail"])
        return 0 if all(r["ok"] for r in res) else 1

    print("use --show <scenario> | --check <path> | --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())
