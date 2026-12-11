#!/usr/bin/env python3
"""Pre-flight gate: turn the ledger from an after-the-fact encyclopedia into
a before-the-action checklist. Pure stdlib, ASCII only.

Usage:
  python preflight_gate.py --show <scenario>          # print the short checklist
  python preflight_gate.py --begin code --target <dir> --out <artifact> [--guards a,b,c] [--artifacts guard=path,guard2=path2] [--capture ids|none|pending:ids]  # BEFORE first edit
  python high_risk_guards.py <guard> <file> --evidence <evidence>  # run each committed guard
  python preflight_gate.py --verify <artifact> [--evidence <evidence>]  # at sign-off
  python preflight_gate.py --dispose <evidence> --guard <g> --as <pit-id|waived:reason>  # settle a RED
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
        "At BEGIN enumerate machine-readable ARTIFACTS this task writes and commit a guard per class",
        "At BEGIN answer --capture <pit-ids|none|pending:ids>; VERIFY cross-checks it against entries in BOTH copies (v6.0.0)",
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
        "At BEGIN enumerate machine-readable ARTIFACTS (patch tables, maps, locale JSON) and commit a guard per class",
        "At BEGIN declare --capture <pit-ids|none|pending:ids>; a trap found by the agent itself must be declared too (v6.0.0)",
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


def begin(scenario, target, out, guards=None, artifacts=None, capture=None):
    """Write the task-start artifact. No artifact means the card was never applied.

    --guards lets a task commit to the guards relevant to ITS target instead of
    the whole scenario pool; that keeps verification strict without forcing
    every task to run every guard (which would just be a heavier rubber stamp).
    --artifacts records the machine-readable files this task will create or
    rewrite as guard=path pairs; VERIFY then requires passing evidence for each
    declared artifact class (the artifact-coverage precondition).
    --capture is the MANDATORY answer to 'did this task find a new trap':
    a comma list of pit ids, `none`, or `pending:<ids>` when the audit is
    still in progress. A missing answer can no longer be forgotten ([240]).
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
    art_specs = []
    for spec in (artifacts.split(",") if artifacts else []):
        if "=" not in spec:
            print("artifact spec must be guard=path: " + spec)
            return 2
        g, p = spec.split("=", 1)
        if not g.strip() or not p.strip():
            print("artifact spec has empty guard or path: " + spec)
            return 2
        art_specs.append({"guard": g.strip(), "target": p.strip()})
    # v6.0 [240]: capture is a required answer, not a prose reminder. Accept a
    # comma list of pit ids, `none`, or `pending:ids`; anything else is a refusal.
    cap_ids = []
    cap_none = False
    cap_pending = False
    raw_cap = (capture or "").strip()
    if not raw_cap:
        print("capture declaration required: use --capture ids|none|pending:ids")
        return 2
    if raw_cap.lower() == "none":
        cap_none = True
    elif raw_cap.lower().startswith("pending:"):
        cap_pending = True
        raw_cap = raw_cap.split(":", 1)[1]
        cap_ids = [x.strip() for x in raw_cap.split(",") if x.strip()]
    else:
        cap_ids = [x.strip() for x in raw_cap.split(",") if x.strip()]
        if not cap_ids:
            print("capture declaration required: use --capture ids|none|pending:ids")
            return 2
        # `none` is exclusive: mixing it with pit ids is a refused answer ([240]).
        if any(x.lower() == "none" for x in cap_ids):
            print("capture 'none' cannot be combined with pit ids")
            return 2
    capture_decl = {"ids": cap_ids, "none": cap_none, "pending": cap_pending}
    artifact = {
        "scenario": scenario,
        "target": str(path.resolve()),
        "started_at": int(time.time()),
        "card": SCENARIOS[scenario],
        "guards": chosen,
        "artifacts": art_specs,
        "capture": capture_decl,
        "tool": "preflight_gate.py",
    }
    with io.open(out, "w", encoding="utf-8") as fh:
        json.dump(artifact, fh, indent=2, sort_keys=True)
    print("PREFLIGHT BEGUN: " + out + " (scenario=" + scenario +
          ", guards=" + ",".join(chosen) +
          ", artifacts=" + ",".join(s["guard"] for s in art_specs) +
          ", capture=" + raw_cap + ")")
    return 0


def verify_artifact(artifact_path, target=None, evidence=None):
    """A BEGIN artifact is only a promise; VERIFY needs proof the guards ran.

    The artifact records the committed guards. Each guard writes one JSONL line
    to the evidence file via `high_risk_guards.py ... --evidence <file>` on BOTH
    pass and fail. Sign-off fails when a committed guard has no ok=true
    evidence, AND when any RED line has no disposition. A RED line is settled
    by --dispose with either a pit id (it was captured into the ledger) or
    `waived:<reason>` (an explicit, reviewable decision). This is what stops
    "that was just my misuse" from silently erasing a real finding.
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
    undisposed = []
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
                elif g and not rec.get("ok"):
                    if not str(rec.get("disposition", "")).strip():
                        undisposed.append(g)
    for g in committed:
        if not proved.get(g):
            findings.append("no passing evidence for committed guard: " + g)
    for g in undisposed:
        findings.append("undisposed RED guard: " + g +
                        " (capture it as a pit or --dispose waived:<reason>)")
    # artifact-coverage precondition: a machine-readable artifact that
    # BEGIN declared must have a PASSING guard record naming that same target.
    # A trap inside an unguarded data file can never turn RED, so without this
    # check the auto-capture mechanism is blind to the artifact class that
    # actually failed ([236]). Evidence targets are stored as basenames.
    for spec in data.get("artifacts", []):
        g = spec.get("guard") if isinstance(spec, dict) else None
        tgt = spec.get("target") if isinstance(spec, dict) else None
        if not g or not tgt:
            findings.append("artifact declaration missing guard or target")
            continue
        want = os.path.basename(str(tgt))
        hit = False
        if evidence and os.path.exists(evidence):
            for line in _read(evidence).splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                got = str(rec.get("target", ""))
                if rec.get("guard") == g and rec.get("ok") and want in got:
                    hit = True
                    break
        if not hit:
            findings.append("no passing evidence for artifact class %s on target %s" % (g, want))
    # v6.0 [240]: a capture declaration is mandatory and must reconcile with
    # the files. Backward compatible with pre-6.0 artifacts only when they carry
    # no guard/evidence commitments at all (a pure check-in); any real task
    # artifact without a capture field is a sign-off failure.
    cap = data.get("capture")
    if cap is None:
        if committed or evidence or data.get("artifacts"):
            findings.append("no capture declaration at BEGIN - answer --capture <pit-ids|none|pending:ids>")
    else:
        ids = cap.get("ids", []) if isinstance(cap, dict) else []
        none_flag = bool(cap.get("none")) if isinstance(cap, dict) else False
        pending_flag = bool(cap.get("pending")) if isinstance(cap, dict) else False
        if none_flag and ids:
            findings.append("capture declares none but also lists pit ids")
        if not ids and not none_flag:
            findings.append("capture declaration is neither pit ids nor none")
        # RED records disposed as a pit id must have been declared at BEGIN.
        if evidence and os.path.exists(evidence):
            for line in _read(evidence).splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                disp = str(rec.get("disposition", "")).strip()
                if disp and not disp.startswith("waived:"):
                    if disp not in ids:
                        findings.append("RED settled as " + disp +
                                        " but that pit id was not declared at BEGIN")
        # Declared ids must have a numbered entry in BOTH copies of the ledger.
        root_md = os.path.join(str(path), "SKILL.md")
        dist_md = os.path.join(str(path), "dist", "SKILL.md")
        # SkillHub trees nest the ZH copy one level deeper ([242]): a path that
        # silently misses the file turns the cross-copy check into a no-op.
        if not os.path.exists(dist_md):
            dist_md = os.path.join(str(path), "dist", "windows-script-encoding", "SKILL.md")
        for pid in ids:
            for label, md in (("root", root_md), ("dist", dist_md)):
                if not os.path.exists(md):
                    continue  # task target is not a skill tree; file check N/A
                if pid not in _read(md):
                    findings.append("declared pit " + pid +
                                    " has no entry in the " + label + " SKILL.md")
    return _result(not findings, findings)


def dispose_evidence(evidence, guard, disposition):
    """Attach a disposition to the newest RED record for one guard.

    RED guard runs are now written to the evidence file. Every RED record must
    be settled before --verify can pass: a numbered pit id means it was
    captured into the ledger, `waived:<reason>` means an explicit decision
    that it is not a pit. A guard with no RED record cannot be disposed -- this
    prevents inventing dispositions for checks that never ran.
    """
    if not os.path.exists(evidence):
        return _result(False, ["evidence file not found: " + evidence])
    lines = _read(evidence).splitlines()
    target = -1
    for i, line in enumerate(lines):
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("guard") == guard and not rec.get("ok"):
            target = i
    if target < 0:
        return _result(False, ["no RED evidence for guard: " + guard])
    rec = json.loads(lines[target])
    rec["disposition"] = disposition
    rec["settled_ts"] = int(time.time())
    lines[target] = json.dumps(rec, sort_keys=True)
    with open(evidence, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + ("\n" if lines else ""))
    return _result(True, ["settled %s as %s" % (guard, disposition)])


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
    ap.add_argument("--artifacts", help="comma-separated guard=path specs for machine-readable artifacts this task writes")
    ap.add_argument("--capture", help="MANDATORY capture answer: pit ids, none, or pending:<ids>")
    ap.add_argument("--verify", help="verify a task-start artifact at sign-off")
    ap.add_argument("--evidence", help="JSONL of guard runs, for --verify")
    ap.add_argument("--dispose", help="evidence JSONL: settle one RED guard record")
    ap.add_argument("--guard", help="guard name for --dispose")
    ap.add_argument("--as", dest="disposition",
                    help="pit id (e.g. [234]) or waived:<reason> for --dispose")
    args = ap.parse_args()

    if args.show:
        return show(args.show)

    if args.dispose:
        if not args.guard or not args.disposition:
            print("--dispose requires --guard and --as")
            return 1
        res = dispose_evidence(args.dispose, args.guard, args.disposition)
        for f in res["findings"]:
            print("  " + f)
        print(("[OK] " if res["ok"] else "[FAIL] ") + "dispose")
        return 0 if res["ok"] else 1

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
        begin("code", d, good_art, "imports,cmd-text", capture="none")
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
        red = os.path.join(d, "red.jsonl")
        with io.open(red, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": false, "ts": 1}\n')
            fh.write('{"guard": "cmd-text", "ok": true, "ts": 2}\n')
        facts.append(("undisposed RED evidence blocks sign-off",
                      not verify_artifact(good_art, d, red)["ok"]))
        # good_art declares capture=none; settling its RED as a pit id the BEGIN
        # never declared is correctly refused ([240]). Use waived here so this
        # case stays coherent with its own declaration.
        facts.append(("RED record can be settled",
                      dispose_evidence(red, "imports", "waived:test-decision")["ok"]))
        facts.append(("disposition alone does not turn a failed guard green",
                      not verify_artifact(good_art, d, red)["ok"]))
        with io.open(red, "a", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": true, "ts": 3}\n')
        facts.append(("settled RED plus a later PASS permits sign-off",
                      verify_artifact(good_art, d, red)["ok"]))
        facts.append(("cannot dispose a guard with no RED record",
                      not dispose_evidence(red, "cmd-text", "waived:test")["ok"]))
        # artifact-coverage precondition must be falsifiable.
        art_art = os.path.join(d, "art.json")
        art_ok = os.path.join(d, "art_ok.jsonl")
        art_wrong = os.path.join(d, "art_wrong.jsonl")
        begin("skill", d, art_art, "json-patch-table",
              "json-patch-table=" + os.path.join(d, "table.json"), capture="none")
        facts.append(("artifact promise without evidence is RED",
                      not verify_artifact(art_art, d, ev)["ok"]))
        with io.open(art_ok, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "json-patch-table", "ok": true, "target": "table.json", "ts": 1}\n')
        facts.append(("artifact promise with matching guard+target evidence is GREEN",
                      verify_artifact(art_art, d, art_ok)["ok"]))
        with io.open(art_wrong, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "json-patch-table", "ok": true, "target": "other.json", "ts": 1}\n')
        facts.append(("artifact promise with wrong-target evidence is RED",
                      not verify_artifact(art_art, d, art_wrong)["ok"]))
        # v6.0 [240] capture declaration: prove green and multiple reds.
        # Reset evidence: earlier cases deliberately left ev with a missing
        # guard line, which must not leak into the capture-none assertion.
        with io.open(ev, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": true, "ts": 1}\n')
            fh.write('{"guard": "cmd-text", "ok": true, "ts": 2}\n')
        facts.append(("capture answer is required at BEGIN",
                      begin("code", d, os.path.join(d, "nocap.json"), "imports") == 2))
        facts.append(("capture none is recorded in the artifact",
                      '"none": true' in _read(good_art)))
        facts.append(("capture none verifies green", verify_artifact(good_art, d, ev)["ok"]))
        undeclared = os.path.join(d, "undeclared.jsonl")
        with io.open(undeclared, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": false, "disposition": "[238]", "ts": 1}\n')
        facts.append(("RED settled as an undeclared pit id is RED",
                      not verify_artifact(good_art, d, undeclared)["ok"]))
        declared_art = os.path.join(d, "declared.json")
        begin("code", d, declared_art, "imports", capture="[238]")
        facts.append(("declared pit id missing from skill tree is RED",
                      not verify_artifact(declared_art, d, undeclared)["ok"]))
        # [242]: the ZH copy lives at dist/<skill>/SKILL.md; prove that path is
        # actually inspected by driving it RED then GREEN on that file alone.
        nest = os.path.join(d, "dist", "windows-script-encoding")
        os.makedirs(nest, exist_ok=True)
        with io.open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write("[238] root trap\n")
        nested_ev = os.path.join(d, "nested.jsonl")
        with io.open(nested_ev, "w", encoding="utf-8") as fh:
            fh.write('{"guard": "imports", "ok": true, "ts": 1}\n')
            fh.write('{"guard": "cmd-text", "ok": false, "disposition": "[238]", "ts": 2}\n')
            fh.write('{"guard": "cmd-text", "ok": true, "ts": 3}\n')
        nested_art = os.path.join(d, "nested.json")
        begin("code", d, nested_art, "imports,cmd-text", capture="[238]")
        with io.open(os.path.join(nest, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write("[999] zh trap\n")
        facts.append(("nested dist missing declared pit drives RED",
                      not verify_artifact(nested_art, d, nested_ev)["ok"]))
        with io.open(os.path.join(nest, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write("[238] zh trap\n")
        facts.append(("nested dist with declared pit clears to GREEN",
                      verify_artifact(nested_art, d, nested_ev)["ok"]))
        facts.append(("declared none and pit ids together is refused",
                      begin("code", d, os.path.join(d, "both.json"), "imports",
                            capture="none,[238]") == 2))
        ok = all(v for _, v in facts)
        for name, v in facts:
            print(("  [OK] " if v else "  [FAIL] ") + name)
        return 0 if ok else 1

    if args.begin:
        if not args.out:
            print("--begin requires --out <artifact>")
            return 2
        return begin(args.begin, args.target or ".", args.out, args.guards, args.artifacts, args.capture)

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

    print("use --show <scenario> | --begin code --target <dir> --out <artifact> --capture <ids|none|pending:ids> | --verify <artifact> | --check <path> | --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())
