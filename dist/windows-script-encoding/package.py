#!/usr/bin/env python3
"""Build a SkillHub-ready zip package for windows-script-encoding.

Usage:  python package.py [--verbose]
        python package.py --selftest   # prove gate 1 blames the right field, and that
                                       # gate 5 goes red on a missing release/entry

What it does:
  1. Runs seven gates (see validate()) before touching the zip.
  2. Zips all skill files under a `windows-script-encoding/` prefix (SkillHub
     expects a folder-wrapped package), excluding repo/runtime artifacts.
  3. Re-opens the zip it just wrote and checks every member against dist/ byte
     for byte — an [OK] before that check would only describe the writer.
  4. Writes dist/windows-script-encoding-<version>.zip and prints a manifest.
     Older packages left in dist/ by the cloud-sync client are reported as INFO,
     because they are residue, not a packaging defect.

SkillHub ships the CHINESE dist copy (dist/windows-script-encoding/); the repo
root holds the ENGLISH GitHub source. This builder packages the dist copy.

Requires pyyaml for gate 1 (the frontmatter gate). An unavailable parser is a
hard stop, never a reason to skip the check — that is exactly how an invalid
frontmatter ships twice. Set PYTHONPATH to the directory that holds it.

Run from the repo root.
"""
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PKG_NAME = "windows-script-encoding"
VERSION = "6.0.0"
DIST_SRC = ROOT / "dist" / PKG_NAME  # Chinese ShipHub-ready copy

# Gate 1 checks every field against its OWN expected type. A whole-block test
# ("every list item is a string") cannot say anything about a scalar field, so a
# `summary` that had turned into a mapping shipped with the whole suite green —
# the gate only ever spoke about lists. Each entry below is a field the skill
# publishes, and the type SkillHub's readers rely on.
FIELD_TYPES = (
    ("name", str),
    ("slug", str),
    ("version", str),
    ("description", str),
    ("summary", str),
    ("read_when", list),
    ("tags", list),
)

# The one YAML mistake that produces this shape, named in the error so the fixer
# does not have to guess: `summary: Families covered: Windows` is either a hard
# parse error or, with the value on the next line, a dict where a string was
# promised.
COLON_SPACE_HINT = (
    " (an ASCII colon-space inside an unquoted scalar turns it into a mapping — "
    "use a dash, or quote the whole value)"
)

# Gate 2 thresholds. Measured: the Chinese copy runs ~90% CJK lines, the English
# root ~1%. Wide margins so a legitimate bilingual example never trips it.
CJK_RATIO_MIN_DIST = 0.30
CJK_LINES_MIN_DIST = 20
CJK_RATIO_MAX_ROOT = 0.15

EXCLUDE_NAMES = {
    ".git", ".github", "dist", "__pycache__", "node_modules",
    "package.py",  # build tool itself, not part of the skill
}
EXCLUDE_SUFFIXES = {".log", ".pid", ".pyc", ".zip", ".bak"}

CJK_RANGE = ("\u4e00", "\u9fff")


def _frontmatter_from_text(text: str) -> str:
    assert text.startswith("---"), "must start with YAML frontmatter"
    parts = text.split("---", 2)
    assert len(parts) >= 3, "frontmatter is not closed by a second ---"
    return parts[1]


def _frontmatter(path: Path) -> str:
    return _frontmatter_from_text(path.read_text(encoding="utf-8"))


def _blame_line(fm_text: str, exc: Exception) -> str:
    """Name the field on the line the parser choked on, when it can be found.

    A plain `ScannerError` reports a line and a column and nothing else, which
    is exactly the "the error points somewhere else" problem: the reader knows
    something is wrong at line 6 but not that the field is `summary`.
    """
    mark = getattr(exc, "problem_mark", None)
    if mark is None:
        return ""
    lines = fm_text.splitlines()
    if not 0 <= mark.line < len(lines):
        return ""
    line = lines[mark.line]
    field = line.split(":", 1)[0].strip() if ":" in line else ""
    return f" — the offending line declares the field '{field}'" if field else ""


def _require_field_types(label: str, fm: dict) -> None:
    """Assert each frontmatter field's own type, by name."""
    for field, expected in FIELD_TYPES:
        if field not in fm:
            raise AssertionError(f"GATE1 FAIL: {field} is missing entirely — file: {label}/SKILL.md")
        value = fm[field]
        if not isinstance(value, expected):
            hint = COLON_SPACE_HINT if expected is str else ""
            raise AssertionError(
                f"GATE1 FAIL: {field} must be {expected.__name__}, "
                f"got {type(value).__name__}{hint} — file: {label}/SKILL.md"
            )
        if expected is list:
            bad = [v for v in value if not isinstance(v, str)]
            if bad:
                raise AssertionError(
                    f"GATE1 FAIL: every {field} item must be str, got "
                    f"{type(bad[0]).__name__} {bad[0]!r} "
                    "(a ': ' inside an unquoted item turns the item into a mapping) "
                    f"— file: {label}/SKILL.md"
                )
            dupes = sorted({v for v in value if value.count(v) > 1})
            if dupes:
                raise AssertionError(
                    f"GATE1 FAIL: {field} has duplicate items {dupes[:3]} — file: {label}/SKILL.md"
                )


def _gate1(label: str, fm_text: str) -> dict:
    """Parse one frontmatter block and type-check it; raise AssertionError naming the field."""
    try:
        import yaml
    except ImportError as exc:  # a missing parser is a hard stop, never a skip
        raise AssertionError(
            "GATE1 FAIL: pyyaml is required for the frontmatter gate — an unavailable parser is "
            "a hard stop, never a reason to skip. Set PYTHONPATH to the directory that holds it "
            "(PYTHONPATH=<shared-pkgs-dir>) and rerun."
        ) from exc
    try:
        fm = yaml.safe_load(fm_text)
    except Exception as exc:  # a YAML syntax error surfaces here
        raise AssertionError(
            f"GATE1 FAIL: {label}/SKILL.md frontmatter does not parse: "
            f"{str(exc).splitlines()[0]}{_blame_line(fm_text, exc)} — file: {label}/SKILL.md"
        ) from exc
    if not isinstance(fm, dict):
        raise AssertionError(
            f"GATE1 FAIL: frontmatter must be a mapping, got {type(fm).__name__} — file: {label}/SKILL.md"
        )
    _require_field_types(label, fm)
    return fm


def _cjk_stats(text: str):
    lo, hi = CJK_RANGE
    lines = [l for l in text.splitlines() if l.strip()]
    cjk_lines = [l for l in lines if any(lo <= ch <= hi for ch in l)]
    ratio = len(cjk_lines) / max(1, len(lines))
    return len(cjk_lines), len(lines), ratio


CHANGELOG_LINE = re.compile(r"^- \*\*v(\d+\.\d+\.\d+)", re.M)
ENTRY_ID = re.compile(r"^\*\*(\[\d+\]|[\u3251-\u33bf])", re.M)


def _history_diff(root_text: str, dist_text: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """Return (root_hist, dist_hist, only_root, only_dist) for the release history.

    Both paren conventions are in use (half-width in the English root, full-width
    in the Chinese copy), so the pattern only captures the version number and
    ignores the date and everything after it.
    """
    root_hist = CHANGELOG_LINE.findall(root_text)
    dist_hist = CHANGELOG_LINE.findall(dist_text)
    only_root = sorted(set(root_hist) - set(dist_hist))
    only_dist = sorted(set(dist_hist) - set(root_hist))
    return root_hist, dist_hist, only_root, only_dist


def _entry_ids(text: str) -> set[str]:
    """Return the numbered entry markers (`**[51]` / `**㉑`) present in text."""
    return set(ENTRY_ID.findall(text))


def gate5(root_text: str, dist_text: str) -> None:
    """Fail unless both copies carry the same release history and entry ids.

    Kept as its own function so `--selftest` can drive it red on purpose: a gate
    that is only ever executed by the happy path has never been watched failing.
    """
    root_hist, dist_hist, only_root, only_dist = _history_diff(root_text, dist_text)
    assert not only_root and not only_dist, (
        f"GATE5 FAIL: release history differs — only in root: {only_root or '[]'}, "
        f"only in dist: {only_dist or '[]'}. Every historical release line must exist "
        "in both copies."
    )
    assert root_hist == dist_hist, (
        f"GATE5 FAIL: release history is in a different ORDER — "
        f"root={root_hist[:6]} dist={dist_hist[:6]}. Same releases, same sequence."
    )
    root_ids = _entry_ids(root_text)
    dist_ids = _entry_ids(dist_text)
    assert root_ids == dist_ids, (
        f"GATE5 FAIL: numbered entries differ — only in root: "
        f"{sorted(root_ids - dist_ids)}, only in dist: {sorted(dist_ids - root_ids)}"
    )


def validate() -> None:
    """Five gates. Each one exists because a release went out without it."""
    root_skill = ROOT / "SKILL.md"
    root_manifest = ROOT / "manifest.yaml"
    dist_skill = DIST_SRC / "SKILL.md"
    dist_manifest = DIST_SRC / "manifest.yaml"
    for p in (root_skill, root_manifest, dist_skill, dist_manifest):
        assert p.exists(), f"{p.relative_to(ROOT)} missing (run from repo root)"

    # ---- gate 1: every field parses, and each carries the type it promises
    # (per-field, so a failure names the field rather than a downstream symptom)
    parsed = {}
    for label, path in (("root", root_skill), ("dist", dist_skill)):
        parsed[label] = _gate1(label, _frontmatter(path))

    # ---- gate 2: the Chinese copy must still be Chinese, and must not BE the English root
    dist_text = dist_skill.read_text(encoding="utf-8")
    root_text = root_skill.read_text(encoding="utf-8")
    n_cjk, n_lines, ratio = _cjk_stats(dist_text)
    assert n_cjk >= CJK_LINES_MIN_DIST and ratio >= CJK_RATIO_MIN_DIST, (
        f"dist/SKILL.md looks like the ENGLISH root: {n_cjk}/{n_lines} CJK lines "
        f"({ratio:.0%}), below the {CJK_RATIO_MIN_DIST:.0%} / {CJK_LINES_MIN_DIST}-line floor. "
        "The English root was probably copied over the Chinese copy."
    )
    r_cjk, r_lines, r_ratio = _cjk_stats(root_text)
    assert r_ratio <= CJK_RATIO_MAX_ROOT, (
        f"root/SKILL.md is {r_ratio:.0%} CJK lines ({r_cjk}/{r_lines}) — the Chinese copy "
        "was probably written back over the English source."
    )
    assert dist_text != root_text, "root and dist SKILL.md are identical — one copy was clobbered"

    # ---- gate 3: one version, five places (the builder constant counts)
    declared = {
        "root/SKILL.md": str(parsed["root"]["version"]),
        "root/manifest.yaml": _manifest_version(root_manifest),
        "dist/SKILL.md": str(parsed["dist"]["version"]),
        "dist/manifest.yaml": _manifest_version(dist_manifest),
        "package.py VERSION": VERSION,
    }
    mismatch = {k: v for k, v in declared.items() if v != VERSION}
    assert not mismatch, f"version disagreement (expected {VERSION}): {mismatch}"

    # ---- gate 4: the two copies enumerate the same NUMBER of triggers.
    # Only the count is checkable mechanically: both lists are translated
    # (`read_when` entries and three `tags` items differ between the copies), so an
    # index-by-index STRING comparison is impossible by design. What keeps index N
    # meaning the same thing on both sides is the maintenance rule — rebuild both
    # lists from one authoritative table — not this gate. Do not claim more than
    # the code does; an earlier version of this comment said "index by index"
    # while the assertion below only compared lengths.
    for key in ("read_when", "tags"):
        a = parsed["root"].get(key) or []
        b = parsed["dist"].get(key) or []
        assert len(a) == len(b), (
            f"'{key}' count differs: root={len(a)} dist={len(b)} — rebuilding both from the "
            "same table is the only way to keep index N meaning the same thing on both sides"
        )

    # ---- gate 5: the same release history and the same numbered entry set on both sides.
    # gate 3 checks ONE version number in five places. It cannot see a whole
    # historical release that never reached the Chinese copy — "the current number
    # agrees" and "every past release is mirrored" are different claims. That gap
    # is not hypothetical: one release (changelog line plus its three entries) was
    # missing from dist/ entirely while all four gates stayed green. The entry-id
    # check is the cheaper companion: it catches a single mirrored entry going
    # missing, which the history check alone would not notice.
    gate5(root_text, dist_text)

    # ---- gate 6: the pre-flight system itself must be present and runnable.
    # v2.0 changed HOW this skill is used (before the action). A usage-model
    # change that ships without its checklist and gate silently reverts to the
    # old read-after-failure behaviour, so make the new mechanism a release
    # precondition. This gate is additive: nothing above is relaxed.
    gate = ROOT / "scripts" / "preflight_gate.py"
    assert gate.exists(), "GATE6 FAIL: scripts/preflight_gate.py missing"
    gate_bytes = gate.read_bytes()
    dist_gate = DIST_SRC / "scripts" / "preflight_gate.py"
    assert dist_gate.exists(), (
        "GATE6 FAIL: dist copy of preflight_gate.py missing — the shipped zip "
        "would document a command that is not in the package"
    )
    assert dist_gate.read_bytes() == gate_bytes, (
        "GATE6 FAIL: dist preflight_gate.py differs from the source copy"
    )
    assert all(b < 128 for b in gate_bytes), (
        "GATE6 FAIL: preflight_gate.py is not pure ASCII"
    )
    for label, text in (("root", root_text), ("dist", dist_text)):
        assert "60-second pre-flight" in text or "60 秒开工前检查" in text, (
            f"GATE6 FAIL: {label} SKILL.md missing the pre-flight card"
        )
        assert "preflight_gate.py" in text, (
            f"GATE6 FAIL: {label} SKILL.md does not point at the gate"
        )
    # Exercise the gate's own self-test: a gate nobody has watched pass on the
    # release path is a gate that may be broken while everything else is green.
    import subprocess
    import sys
    proc = subprocess.run([sys.executable, str(gate), "--self-test"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, (
        "GATE6 FAIL: preflight_gate.py --self-test failed: " + proc.stdout + proc.stderr
    )

    # ---- gate 7: the prevention system must be present, proved and used.
    # v4.0 changed the mechanism from "read the card" to "write a BEGIN artifact
    # before the first edit and VERIFY it at sign-off". A usage-model change
    # that ships without its guards silently reverts to an encyclopedia.
    guards = ROOT / "scripts" / "high_risk_guards.py"
    dist_guards = DIST_SRC / "scripts" / "high_risk_guards.py"
    assert guards.exists() and dist_guards.exists(), (
        "GATE7 FAIL: high_risk_guards.py missing from root or dist"
    )
    guards_bytes = guards.read_bytes()
    assert dist_guards.read_bytes() == guards_bytes, (
        "GATE7 FAIL: dist high_risk_guards.py differs from the source copy"
    )
    assert all(b < 128 for b in guards_bytes), (
        "GATE7 FAIL: high_risk_guards.py is not pure ASCII"
    )
    proc2 = subprocess.run([sys.executable, str(guards), "--self-test"],
                           capture_output=True, text=True)
    assert proc2.returncode == 0, (
        "GATE7 FAIL: high_risk_guards.py --self-test failed: " + proc2.stdout + proc2.stderr
    )
    # v5.0: the four new machine guards must be declared, present in both
    # copies, and proved by the guard suite itself (red AND green cases).
    guards_src = guards.read_text(encoding="utf-8")
    for name in ("token-count", "argparse-choice", "cross-copy", "py-compile"):
        assert ('"%s"' % name) in guards_src, (
            "GATE7 FAIL: machine guard '%s' not declared in high_risk_guards.py" % name
        )
    # preflight must enforce guard evidence, not just check-in artifacts.
    preflight = ROOT / "scripts" / "preflight_gate.py"
    dist_preflight = DIST_SRC / "scripts" / "preflight_gate.py"
    assert preflight.exists() and dist_preflight.exists(), (
        "GATE7 FAIL: preflight_gate.py missing from root or dist"
    )
    assert preflight.read_bytes() == dist_preflight.read_bytes(), (
        "GATE7 FAIL: dist preflight_gate.py differs from the source copy"
    )
    pf_src = preflight.read_text(encoding="utf-8")
    for token in ("--guards", "--evidence", "no passing evidence"):
        assert token in pf_src, (
            "GATE7 FAIL: preflight_gate.py does not enforce guard evidence (%s)" % token
        )
    proc3 = subprocess.run([sys.executable, str(preflight), "--self-test"],
                           capture_output=True, text=True)
    assert proc3.returncode == 0, (
        "GATE7 FAIL: preflight_gate.py --self-test failed: " + proc3.stdout + proc3.stderr
    )
    ledger = ROOT / "data" / "recurrence.json"
    assert ledger.exists(), "GATE7 FAIL: data/recurrence.json missing"
    rec = json.loads(ledger.read_text(encoding="utf-8"))
    for trap in ("cmd_text", "dist_pycache", "token_substring", "argparse_dual_role",
                 "cjk_quote", "cross_copy_drift", "bash_regex_escape"):
        assert rec.get("promoted", {}).get(trap), (
            "GATE7 FAIL: recurrence '%s' reached MUST_PROMOTE but is not promoted" % trap
        )
    for label, text in (("root", root_text), ("dist", dist_text)):
        assert "--begin" in text and "--verify" in text and "--evidence" in text, (
            f"GATE7 FAIL: {label} SKILL.md does not require the BEGIN/VERIFY-with-evidence artifact"
        )



    # ---- gate 8: auto-capture must leave a trace (v6.0.0).
    # v6.0 made "capture new traps" a policy but guards wrote evidence only on
    # success, so a RED run could be re-labelled "misuse" and the evidence file
    # recreated. A usage-model/enforcement change that ships without its
    # mechanism silently reverts to self-judgment. Additive: nothing relaxed.
    for token in ("undisposed RED guard", "--dispose", "dispose_evidence"):
        assert token in pf_src, (
            "GATE8 FAIL: preflight_gate.py cannot settle RED evidence (%s)" % token
        )
    for token in ('"disposition": ""', "if args.evidence:"):
        assert token in guards_src, (
            "GATE8 FAIL: high_risk_guards.py does not record RED runs (%s)" % token
        )
    assert "PRECONDITION FAIL" in guards_src, (
        "GATE8 FAIL: cross-copy does not refuse translated anchors"
    )
    for label, text in (("root", root_text), ("dist", dist_text)):
        for token in ("[234]", "[235]", "v6.0.0", "--dispose"):
            assert token in text, (
                "GATE8 FAIL: %s SKILL.md missing v6.0 auto-capture mechanism (%s)" % (label, token)
            )
    proc4 = subprocess.run([sys.executable, str(preflight), "--self-test"],
                           capture_output=True, text=True)
    assert proc4.returncode == 0, (
        "GATE8 FAIL: preflight RED-disposition self-test failed: " + proc4.stdout + proc4.stderr
    )



    # ---- gate 9: artifact-coverage mechanism must ship (v6.0.0, [236]).
    # A guard list that covers only scripts leaves hand-written data files
    # unguarded; auto-capture then cannot see traps in that artifact class.
    for name in ("json-patch-table",):
        assert ('"%s"' % name) in guards_src, (
            "GATE9 FAIL: machine guard '%s' not declared in high_risk_guards.py" % name
        )
    # Common tokens (entry id, version) must be in BOTH copies.
    for label, text in (("root", root_text), ("dist", dist_text)):
        for token in ("[236]", "v6.0.0"):
            assert token in text, (
                "GATE9 FAIL: %s SKILL.md missing v6.0 artifact-coverage mechanism (%s)" % (label, token)
            )
    # Language tokens belong to their own copy (root=EN, dist=ZH). Requiring
    # both in both copies is a checker-scope error ([211]/[214]), not bad data.
    for label, text, token in (("root", root_text, "Guard-coverage precondition"),
                               ("dist", dist_text, "守卫覆盖面前提")):
        assert token in text, (
            "GATE9 FAIL: %s SKILL.md missing v6.0 artifact-coverage mechanism (%s)" % (label, token)
        )
    proc5 = subprocess.run([sys.executable, str(guards), "--self-test"],
                           capture_output=True, text=True)
    assert proc5.returncode == 0, (
        "GATE9 FAIL: high_risk_guards self-test after adding artifact guard: " + proc5.stdout + proc5.stderr
    )

    # ---- gate 10: the v6.0.0 convergence itself must ship ([237]-[242]).
    # A batch of fixes that only edit prose can pass gates 1-9 while the actual
    # mechanism (capture declaration, drift repair, version convergence) is
    # missing from the packaged copies. Additive: nothing above is relaxed.
    for label, text in (("root", root_text), ("dist", dist_text)):
        for token in ("[237]", "[238]", "[239]", "[240]", "[241]", "[242]", "[243]", "[244]"):
            assert token in text, (
                "GATE10 FAIL: %s SKILL.md missing v6.0 trap %s" % (label, token)
            )
        # Version convergence: exactly one v6.0 release line, no live 7.x/8.x.
        v6_lines = [l for l in text.splitlines()
                    if l.startswith("- **v6.0.0**: ") or l.startswith("- **v6.0.0**：")]
        assert len(v6_lines) == 1, (
            "GATE10 FAIL: %s must have exactly one folded v6.0 release line" % label
        )
        stray = [l for l in text.splitlines()
                 if l.startswith("- **v7.0") or l.startswith("- **v8.0")]
        assert not stray, "GATE10 FAIL: %s still declares a v7/v8 release line" % label
        assert "| 7.x |" not in text, (
            "GATE10 FAIL: %s era map still carries a 7.x row" % label
        )
        # [244]: declared-field gates cannot see ordinary-text residue left by
        # a version-chain convergence. Sweep the surfaces that drifted here.
        residue = re.search(r"v[78]\.0", text)
        assert residue is None, (
            "GATE10 FAIL: %s SKILL.md still carries draft-version residue %s" %
            (label, residue.group(0) if residue else "")
        )
        for stale in ("Local update only, not published.", "仅本地更新，未发布。"):
            assert stale not in v6_lines[0], (
                "GATE10 FAIL: %s v6.0.0 release line still says unpublished" % label
            )
    # capture-declaration mechanism must be present in BOTH script copies.
    for label, src in (("root", pf_src), ("dist", DIST_SRC / "scripts" / "preflight_gate.py")):
        body = src.read_text(encoding="utf-8") if hasattr(src, "read_text") else src
        for token in ("--capture", "capture declaration required", "no capture declaration"):
            assert token in body, (
                "GATE10 FAIL: %s preflight_gate.py missing capture mechanism (%s)" % (label, token)
            )
        residue = re.search(r"v[78]\.0", body)
        assert residue is None, (
            "GATE10 FAIL: %s preflight_gate.py still carries draft-version residue %s" %
            (label, residue.group(0) if residue else "")
        )
    # The two historical read_when drifts must not come back: check same-index
    # semantic anchors using a real YAML parse of both frontmatters.
    try:
        import yaml
    except ImportError as exc:
        raise AssertionError("GATE10 FAIL: PyYAML unavailable - hard stop: " + str(exc))
    en_fm = yaml.safe_load(_frontmatter(ROOT / "SKILL.md"))
    zh_fm = yaml.safe_load(_frontmatter(DIST_SRC / "SKILL.md"))
    en_rw = en_fm["read_when"]
    zh_rw = zh_fm["read_when"]
    assert len(en_rw) == len(zh_rw) == 282, (
        "GATE10 FAIL: read_when parity must be 282/282, got %d/%d" %
        (len(en_rw), len(zh_rw))
    )
    for idx, token in ((6, "i18n"), (18, "EdgeOne"), (84, "抽模块"),
                       (128, "导出视频")):
        assert token in zh_rw[idx], (
            "GATE10 FAIL: ZH read_when[%d] drifted back (missing %s)" % (idx, token)
        )
    for idx, token in ((6, "i18n"), (18, "EdgeOne"), (84, "module"), (128, "video")):
        assert token in en_rw[idx], (
            "GATE10 FAIL: EN read_when[%d] anchor lost (missing %s)" % (idx, token)
        )
    proc6 = subprocess.run([sys.executable, str(preflight), "--self-test"],
                           capture_output=True, text=True)
    assert proc6.returncode == 0, (
        "GATE10 FAIL: preflight capture self-test: " + proc6.stdout + proc6.stderr
    )
    # [243]: prove the CLI entry point actually wires --capture through to
    # begin(), not just the inner function the self-test calls directly.
    import tempfile as _tf
    _cli_dir = _tf.mkdtemp(prefix="wse-cli-")
    _cli_art = str(Path(_cli_dir) / "begin.json")
    _base = [sys.executable, str(preflight), "--begin", "skill",
             "--target", str(ROOT), "--out", _cli_art]
    _missing = subprocess.run(_base, capture_output=True, text=True)
    assert _missing.returncode == 2, (
        "GATE10 FAIL: CLI BEGIN without --capture must refuse ([243])"
    )
    _present = subprocess.run(_base + ["--capture", "none"],
                              capture_output=True, text=True)
    assert _present.returncode == 0 and '"none": true' in Path(_cli_art).read_text(encoding="utf-8"), (
        "GATE10 FAIL: CLI BEGIN with --capture must persist the declaration ([243]): "
        + _present.stdout + _present.stderr
    )

def _manifest_version(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("version:"):
            return line.split(":", 1)[1].strip().strip('"').strip("'")
    return "<missing>"


def collect_files() -> list[Path]:
    files = []
    for p in sorted(DIST_SRC.rglob("*")):
        if not p.is_file():
            continue
        if any(part in EXCLUDE_NAMES for part in p.relative_to(DIST_SRC).parts):
            continue
        if p.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        files.append(p)
    return files


SELFTEST_CASES = (
    (
        "a well-formed frontmatter must be accepted (control — without this the \
negative cases prove nothing)",
        """---
name: demo
slug: demo
version: "9.9.9"
description: a demo frontmatter
summary: a plain one-line summary
read_when:
  - 'one'
tags:
  - 'demo'
---
""",
        None,
    ),
    (
        "a summary that became a mapping (value pushed to the next line) — gate 1 must \
blame summary, not read_when",
        """---
name: demo
slug: demo
version: "9.9.9"
description: a demo frontmatter
summary:
  Families covered: Windows
read_when:
  - 'one'
tags:
  - 'demo'
---
""",
        ("GATE1 FAIL", "summary must be str", "got dict", "colon-space"),
    ),
    (
        "the same colon-space kept on the summary line — a parse error must still name the \
field, not just a line number",
        """---
name: demo
slug: demo
version: "9.9.9"
description: a demo frontmatter
summary: Families covered: Windows
read_when:
  - 'one'
tags:
  - 'demo'
---
""",
        ("GATE1 FAIL", "does not parse", "declares the field 'summary'"),
    ),
    (
        "a read_when item with ': ' — here the field really is read_when, and the message \
should say so",
        """---
name: demo
slug: demo
version: "9.9.9"
description: a demo frontmatter
summary: a plain one-line summary
read_when:
  - 'a': b
tags:
  - 'demo'
---
""",
        ("GATE1 FAIL", "read_when", "must be str", "got dict"),
    ),
)

# Gate 5's own cases. Kept apart from SELFTEST_CASES because those assert on the
# text of a GATE1 message; sharing the tuple would make the assertion below
# meaningless. Each case is (title, root_text, dist_text, expected substrings);
# expected=None means the pair must be ACCEPTED.
GATE5_SELFTEST_CASES = (
    (
        "identical release history and identical entry ids must pass (control)",
        "- **v2.0.0 (2026-01-01)**: x\n- **v1.9.0 (2025-12-01)**: y\n\n**[51] an entry\n",
        "- **v2.0.0（2026-01-01）**: 中文\n- **v1.9.0（2025-12-01）**: 中文\n\n**[51] 一条条目\n",
        None,
    ),
    (
        "dist missing the newest release — the exact shape of the defect that shipped green",
        "- **v2.0.0 (2026-01-01)**: x\n- **v1.9.0 (2025-12-01)**: y\n",
        "- **v1.9.0（2025-12-01）**: 中文\n",
        ("GATE5 FAIL", "only in root", "2.0.0"),
    ),
    (
        "same releases, different order — the set is equal, so only the order check can catch it",
        "- **v2.0.0 (2026-01-01)**: x\n- **v1.9.0 (2025-12-01)**: y\n",
        "- **v1.9.0（2025-12-01）**: 中文\n- **v2.0.0（2026-01-01）**: 中文\n",
        ("GATE5 FAIL", "different ORDER"),
    ),
    (
        "an entry id present on one side only",
        "**[51] a\n**[52] b\n",
        "**[51] a\n",
        ("GATE5 FAIL", "[52]"),
    ),
)


def selftest() -> int:
    """Feed the gates inputs that are wrong in specific ways and read the verdicts.

    The point is not that a bad input is rejected — it is that the rejection names
    the right field. A gate whose message points at `read_when` when `summary` is
    broken costs more time than no gate at all. Gate 5 gets the same treatment: a
    gate nobody has ever watched fail is a gate nobody has tested.
    """
    failures = 0
    for title, text, expected in SELFTEST_CASES:
        print(f"[selftest] case: {title}")
        try:
            _gate1("selftest", _frontmatter_from_text(text))
        except AssertionError as e:
            message = str(e)
            print(f"           rejected -> {message}")
            if expected is None:
                print("           FAIL: a valid frontmatter was rejected")
                failures += 1
                continue
            missing = [t for t in expected if t not in message]
            if missing:
                print(f"           FAIL: message does not mention {missing}")
                failures += 1
            elif "summary" in message and "read_when" in message:
                print("           FAIL: message names both summary and read_when — ambiguous")
                failures += 1
            else:
                print("           PASS: names the right field, the expected type and the actual type")
        else:
            if expected is None:
                print("           PASS: accepted, as it should be")
            else:
                print("           FAIL: the broken frontmatter was accepted without a word")
                failures += 1
        print()
    for title, root_text, dist_text, expected in GATE5_SELFTEST_CASES:
        print(f"[selftest] case: {title}")
        try:
            gate5(root_text, dist_text)
        except AssertionError as e:
            message = str(e)
            print(f"           rejected -> {message}")
            if expected is None:
                print("           FAIL: a sound pair of copies was rejected")
                failures += 1
            else:
                missing = [t for t in expected if t not in message]
                if missing:
                    print(f"           FAIL: message does not mention {missing}")
                    failures += 1
                else:
                    print("           PASS: names the gate and the offending release/entry")
        else:
            if expected is None:
                print("           PASS: accepted, as it should be")
            else:
                print("           FAIL: a broken pair of copies was accepted without a word")
                failures += 1
        print()
    total = len(SELFTEST_CASES) + len(GATE5_SELFTEST_CASES)
    print(f"[selftest] {total - failures}/{total} cases behaved correctly")
    return 0 if failures == 0 else 1


def _arcnames(files: list[Path]) -> list[str]:
    return [(Path(PKG_NAME) / p.relative_to(DIST_SRC)).as_posix() for p in files]


def verify_package(out_zip: Path, files: list[Path]) -> list[str]:
    """Return the defects in the artifact just written; empty means it is sound.

    "A file with the right name exists" is not the same claim as "the package
    is the source". A zip missing a member, carrying an unexpected one, or
    holding a member that no longer matches dist/ is a packaging failure, and it
    must not be printed as a footnote under an [OK].
    """
    if not out_zip.exists():
        return [f"{out_zip.name} was not written"]
    expected = _arcnames(files)
    problems: list[str] = []
    with zipfile.ZipFile(out_zip) as zf:
        names = zf.namelist()
        missing = sorted(set(expected) - set(names))
        extra = sorted(set(names) - set(expected))
        if missing:
            problems.append(f"missing member(s) {missing}")
        if extra:
            problems.append(f"unexpected member(s) {extra}")
        for path, arc in zip(files, expected):
            if arc in names and zf.read(arc) != path.read_bytes():
                problems.append(f"member does not match its source: {arc}")
    return problems


def main(verbose: bool = False) -> int:
    try:
        validate()
    except AssertionError as e:
        print(f"[FAIL] {e}")
        return 1
    except Exception as e:  # anything else is a bug in this builder, say so
        print(f"[FAIL] unexpected error during validation: {type(e).__name__}: {e}")
        return 1

    out_dir = ROOT / "dist"
    out_dir.mkdir(exist_ok=True)
    out_zip = out_dir / f"{PKG_NAME}-{VERSION}.zip"

    files = collect_files()
    arcnames = _arcnames(files)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, arc in zip(files, arcnames):
            zf.write(path, arc)

    # The artifact is checked before it is announced: an [OK] that precedes the
    # check is a statement about the writer, not about the file.
    problems = verify_package(out_zip, files)
    if problems:
        print(f"[FAIL] package does not match the source: {'; '.join(problems)}")
        return 1

    print(f"[OK] {out_zip}")
    print(f"     {len(files)} files, prefix '{PKG_NAME}/', verified against dist/ byte for byte")
    for arc in arcnames:
        print(f"       - {arc}")

    # Older packages sitting in dist/ are residue from the cloud-sync client, not
    # a defect — the current package was verified above. This used to print at
    # WARN level, permanently, about something that was never wrong: a warning
    # that cannot be cleared is how a real one gets ignored.
    stale = sorted(z.name for z in out_dir.glob(f"{PKG_NAME}-*.zip") if z.name != out_zip.name)
    if stale:
        print(f"[INFO] dist/ also holds older package(s) {', '.join(stale)} — sync-client residue, "
              "not a packaging defect (see --verbose)")
        if verbose:
            print("       The package above was verified against dist/ byte for byte, so these are")
            print("       not part of this release. They may be held open by the sync client, in")
            print("       which case deleting them hangs and rm -f never returns — remove them from")
            print("       the sync client instead of from a shell.")
    elif verbose:
        print("[INFO] dist/ holds no older packages")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        sys.exit(selftest())
    sys.exit(main(verbose="--verbose" in args))
