#!/usr/bin/env python3
"""Turn the high-frequency ledger traps into runnable pre-action guards.

The ledger alone is an encyclopedia: it is searched by symptom, and a trap has
no symptom before it fires. This module makes the recurring, machine-judgable
traps into commands that can be run BEFORE the action, and adds a recurrence
counter so a trap caught twice is forced to become a machine guard (C).

Pure stdlib, ASCII only. Every guard ships with a red AND a green case in
--self-test: a guard never watched failing is not a guard.

Usage:
  python high_risk_guards.py --list
  python high_risk_guards.py gate-exit <file>
  python high_risk_guards.py palette <file> --allowed a,b,c
  python high_risk_guards.py acl <catalog-file> --fn name --forbid anon,authenticated
  python high_risk_guards.py b64 <file>
  python high_risk_guards.py seam <producer-file> <consumer-file>
  python high_risk_guards.py catalog <ddl-file> --columns col1,col2
  python high_risk_guards.py checkpoint <url-file>
  python high_risk_guards.py dom-scope <html-file> --container ID --token CLASS
  python high_risk_guards.py recurrence <ledger> --hit <trap-id>
  python high_risk_guards.py recurrence <ledger> --show
  python high_risk_guards.py recurrence <ledger> --promote <trap-id>
  python high_risk_guards.py imports <script-file>
  python high_risk_guards.py cmd-text <command-file>
  python high_risk_guards.py dist-files <dist-dir> --manifest <manifest-file>
  python high_risk_guards.py token-count <script> --token NAME
  python high_risk_guards.py argparse-choice <script>
  python high_risk_guards.py cross-copy <fileA> <fileB> --prefix PREFIX
  python high_risk_guards.py py-compile <script>
  python high_risk_guards.py json-patch-table <table.json> --targets <dir1|dir2> --keys f,o,n
  python high_risk_guards.py --self-test
"""
import argparse
import base64
import json
import os
import re
import sys
import tempfile
import time

GUARDS = {
    "gate-exit": "a pipeline into tail/head/grep followed by $? reads the LAST stage's status",
    "palette": "a class token not in the design-system palette silently renders wrong",
    "acl": "create/replace re-grants EXECUTE to anon/authenticated/PUBLIC after revoke",
    "b64": "a hand-copied base64 fails UTF-8 round-trip or is not canonical",
    "seam": "one slice's output fields never reach the next slice's consumer (dead chain)",
    "catalog": "a column name guessed instead of read from the catalog dump (user_id vs owner_id)",
    "checkpoint": "a /checkpoint/ verification page accepted as the real store page",
    "dom-scope": "a strike price matched outside the buybox scope, inventing a discount",
    "recurrence": "a trap hit twice is a prevention failure: promote it to a machine guard",
    "imports": "a syntax-valid maintenance script references a module it never imported",
    "cmd-text": "a command text carries a token the host scanner blocks before the command runs",
    "dist-files": "a package omits runtime data files or carries generated pyc",
    "token-count": "a literal count/replace also fits inside a longer identifier",
    "argparse-choice": "a --flag is both a positional choice and a declared option",
    "cross-copy": "a list row present in one language copy is missing in another",
    "py-compile": "a CJK literal closed by a stray ASCII quote fails only at compile time",
    "json-patch-table": "a hand-written JSON patch/anchor table has bad keys, broken JSON or anchors that do not match the target",
}


def _read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _result(ok, findings):
    return {"ok": bool(ok), "findings": findings}


# ---- gate-exit: command chain whose exit code is swallowed by a pipeline ----
_PIPE_TAIL = re.compile(r"\|\s*(tail|head|grep)\b", re.I)


def gate_exit(text):
    lines = text.splitlines()
    findings = []
    for i, line in enumerate(lines):
        if not _PIPE_TAIL.search(line):
            continue
        window = "\n".join(lines[i:i + 4])
        if "$?" in window:
            findings.append("line %d: pipeline feeds tail/head/grep and $? is read nearby" % (i + 1))
    return _result(not findings, findings)


# ---- palette: class tokens that are not declared in the design system ----
_TOKEN = re.compile(r"\b(bg|text|border|ring|from|to|via)-[a-z][a-z0-9-]*\b", re.I)


def palette(text, allowed):
    allowed = set(x.strip() for x in allowed.split(",") if x.strip())
    findings = []
    for i, line in enumerate(text.splitlines(), 1):
        for m in _TOKEN.finditer(line):
            tok = m.group(0)
            if tok not in allowed:
                findings.append("line %d: token '%s' not in palette" % (i, tok))
    return _result(not findings, findings)


# ---- acl: forbidden roles given EXECUTE in a catalog (proacl) dump ----
_GRANT = re.compile(r"(\w+)=([^/\s]*X[^/\s]*)", re.I)


def acl(text, fn, forbid):
    forbid = set(x.strip().lower() for x in forbid.split(",") if x.strip())
    findings = []
    for line in text.splitlines():
        if fn and fn not in line:
            continue
        for role, flags in _GRANT.findall(line):
            if role.lower() in forbid and "X" in flags.upper():
                findings.append("%s has EXECUTE via '%s'" % (role, line.strip()[:90]))
            if role == "" and "X" in flags.upper():
                findings.append("PUBLIC has EXECUTE via '%s'" % line.strip()[:90])
    return _result(not findings, findings)


# ---- b64: a base64 payload must be canonical and UTF-8 decodable ----
def b64(text):
    findings = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        try:
            raw = base64.b64decode(s, validate=True)
        except Exception as exc:
            findings.append("line %d: not valid base64 (%s)" % (i, type(exc).__name__))
            continue
        if base64.b64encode(raw).decode("ascii") != s:
            findings.append("line %d: non-canonical base64 (hand-edited?)" % i)
        try:
            raw.decode("utf-8")
        except Exception:
            findings.append("line %d: decoded bytes are not UTF-8" % i)
    return _result(not findings, findings)


# ---- seam: producer fields must appear in the consumer's mapping ----
_FIELD = re.compile(r"\bp_[a-z][a-z0-9_]*\b")


def seam(producer, consumer):
    prod = set(_FIELD.findall(producer))
    cons = _FIELD.findall(consumer)
    unmapped = sorted(f for f in prod if f not in cons)
    findings = ["field '%s' declared by producer but absent from consumer mapping" % f for f in unmapped]
    return _result(not findings, findings)


# ---- catalog: column identifiers must exist in the observed catalog ----
_IDENT = re.compile(r"\b[a-z][a-z0-9_]*\b", re.I)
_SQL_STOP = {
    "select", "from", "where", "and", "or", "join", "on", "as", "insert", "into",
    "values", "update", "set", "delete", "create", "table", "text", "uuid", "not",
    "null", "primary", "key", "references", "default", "public", "auth", "uid",
    "security", "definer", "language", "plpgsql", "begin", "end", "if", "then",
    "raise", "exception", "using", "errcode", "return", "returns", "grant", "revoke",
}


def catalog(ddl, columns):
    """Flag column-like identifiers in DDL that are absent from the catalog dump.
    Only checks identifiers written as p_<name> params or quoted names, plus a
    caller-supplied suspect list - never every bare word (that would cry wolf).
    """
    known = set(x.strip().lower() for x in columns.split(",") if x.strip())
    suspects = set(m.group(1).lower() for m in re.finditer(r"\bp_([a-z][a-z0-9_]*)\b", ddl, re.I))
    suspects |= set(m.group(1).lower() for m in re.finditer(r'"([a-z][a-z0-9_]*)"', ddl))
    findings = ["identifier '%s' used in DDL but absent from catalog columns" % s
                for s in sorted(suspects - known)]
    return _result(not findings, findings)


# ---- checkpoint: an intermediate verification page is not the target page ----
_VERIFY_MARK = re.compile(r"/(checkpoint|verify|challenge|captcha)/|continue-shopping|robot check", re.I)


def checkpoint(url_text):
    findings = []
    for i, line in enumerate(url_text.splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        if _VERIFY_MARK.search(s):
            findings.append("line %d: verification/intermediate URL '%s' - not a store page, retry" % (i, s[:100]))
    return _result(not findings, findings)


# ---- dom-scope: a strike price must sit inside the buybox container ----
def dom_scope(html, container, token):
    """Two evidence lines: container must exist, and the token must occur within
    its bounded block. A token found only outside is a recommendation-card price.
    Bounded by the next same-tag close after the container marker (conservative).
    """
    findings = []
    lines = html.splitlines()
    start = None
    for i, line in enumerate(lines):
        if container in line:
            start = i
            break
    if start is None:
        return _result(False, ["container '%s' not present in DOM snapshot" % container])
    # Only the bounded container block counts. A wide character window (e.g.
    # 1500 chars past the marker) swallows recommendation-card prices and makes
    # the guard always green - proved by the red case in self-test.
    depth = 0
    end = start
    for i in range(start, len(lines)):
        depth += lines[i].count("<div")
        depth -= lines[i].count("</div>")
        end = i
        # A single-line self-closed div must stop HERE; requiring i > start
        # swallows the next sibling (the recommendation block) and goes green.
        if depth <= 0 and "</div>" in lines[i]:
            break
    window = "\n".join(lines[start:end + 1])
    if token not in window:
        findings.append("token '%s' (strike price) found outside container '%s' scope" % (token, container))
    return _result(not findings, findings)


# ---- imports: catch a NameError that py_compile cannot see ----
_KNOWN_MODULES = (
    "json", "os", "sys", "re", "io", "shutil", "tempfile", "subprocess",
    "hashlib", "zipfile", "base64", "argparse", "time", "pathlib",
)


def imports(text):
    """Flag `module.` use without `import module` for common stdlib modules.

    Scope is a single maintenance script, not prose. py_compile only checks
    grammar; a missing import is a runtime failure that lands in the write stage.
    """
    findings = []
    imported = set()
    # Scan live code only: comments, docstrings and f.write(...) fixtures carry
    # module.name text as DATA, not as a call. A guard that scans itself will
    # otherwise trip on its own diagnostic strings and comments.
    code_lines = [ln for ln in text.splitlines()
                  if not ln.lstrip().startswith("#") and ".write(" not in ln]
    code = "\n".join(code_lines)
    for m in re.finditer(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_]*)", code, re.M):
        imported.add(m.group(1))
    for mod in _KNOWN_MODULES:
        if re.search(r"\b%s\s*\." % re.escape(mod), code) and mod not in imported:
            findings.append("module '%s' is used but never imported" % mod)
    # pathlib.Path calls are already caught by the \bpathlib\s*\. rule above.
    # A dedicated "Path(" string test also matches this guard's own diagnostic
    # text ("...pathlib.Path was never imported"), a self-reference false
    # positive, so it is intentionally omitted.
    return _result(not findings, findings)


# ---- cmd-text: tokens the host blocks before a command ever runs ----
_DEFAULT_BLOCKED = ("powershell", "cmd.exe", "cmd /k", "python -s", "rm -f", "del /f")


def cmd_text(text, forbid=""):
    """Scan ONLY a command-text file, never documentation.

    A banned literal inside a prompt, log line or JSON body is enough for the
    host scanner to reject the whole invocation. Move the payload into a file
    and run the file by path instead of arguing with the scanner.
    """
    tokens = [x.strip().lower() for x in (forbid.split(",") if forbid else _DEFAULT_BLOCKED) if x.strip()]
    findings = []
    low = text.lower()
    for tok in tokens:
        if tok in low:
            findings.append("command text contains blocked token '%s' - move payload to a file" % tok)
    return _result(not findings, findings)


# ---- dist-files: runtime data present, generated garbage absent ----
def dist_files(dist_dir, manifest):
    """Verify the manifest's runtime files exist and no pyc/__pycache__ ships."""
    findings = []
    root = os.path.abspath(dist_dir)
    if not os.path.isdir(root):
        return _result(False, ["dist directory not found: " + dist_dir])
    for i, line in enumerate(_read(manifest).splitlines(), 1):
        rel = line.strip()
        if not rel or rel.startswith("#"):
            continue
        if not os.path.exists(os.path.join(root, rel)):
            findings.append("manifest line %d: '%s' missing from dist" % (i, rel))
    for base, dirs, files in os.walk(root):
        if "__pycache__" in dirs:
            findings.append("generated directory under dist: " + os.path.relpath(os.path.join(base, "__pycache__"), root))
            dirs.remove("__pycache__")
        for name in files:
            if name.endswith(".pyc"):
                findings.append("generated bytecode under dist: " + os.path.relpath(os.path.join(base, name), root))
    return _result(not findings, findings)



# ---- token-count: a literal count/replace that also fits inside a longer name ----
def token_count(text, token):
    """Flag plain str.count/str.replace on a token that is also a proper
    substring of a longer identifier in the same script (BULK_THRESHOLD inside
    CDRIVE_BULK_THRESHOLD). The plain op over-counts and a global replace
    corrupts the longer name; a word-boundary regex is the safe form.
    """
    findings = []
    if not token:
        return _result(False, ["token-count needs --token NAME"])
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
    longer = sorted(w for w in words if token in w and w != token)
    if not longer:
        return _result(True, [])
    pat = re.compile(r"\.count\(\s*['\"]" + re.escape(token) + r"['\"]"
                     r"|\.replace\(\s*['\"]" + re.escape(token) + r"['\"]")
    for i, line in enumerate(text.splitlines(), 1):
        if pat.search(line):
            findings.append("line %d: plain count/replace on '%s' also matches %s - use a word boundary"
                            % (i, token, ",".join(longer[:3])))
    return _result(not findings, findings)


# ---- argparse-choice: a flag both in positional choices and declared as option ----
def argparse_choice(text):
    """Flag a --flag string in a positional add_argument choices= list when the
    same file also declares that flag as an option. argparse consumes --flag as
    an option before it can ever be read as the positional value.
    """
    # Read live code only: a self-test embeds fake add_argument calls inside
    # f.write(...) string payloads; treating those as code is a false positive.
    text = "\n".join(line for line in text.splitlines() if ".write(" not in line)
    findings = []
    opt_flags = set(re.findall(r"add_argument\(\s*['\"](--[a-z][a-z0-9-]*)['\"]", text))
    choice_flags = set()
    for m in re.finditer(r"choices\s*=\s*\[([^\]]*)\]", text):
        for f in re.findall(r"['\"](--[a-z][a-z0-9-]*)['\"]", m.group(1)):
            choice_flags.add(f)
    for f in sorted(opt_flags & choice_flags):
        findings.append("flag '%s' is both a positional choice and an option - argparse reads it as an option" % f)
    return _result(not findings, findings)


# ---- cross-copy: a list row must exist in every language copy ----
def cross_copy(text_a, text_b, prefix):
    """Compare the set of lines starting with prefix across two copies. A row
    present in one copy but missing in the other is silent drift (an English
    script table omitting a script the Chinese copy lists).
    """
    if not prefix:
        return _result(False, ["cross-copy needs --prefix"])
    # v7.0: enforce the precondition. This guard compares RAW text, so it can
    # only be used on byte-identical anchors. Pointing it at translated copies
    # produced a false red with hundreds of meaningless diff lines ([234]).
    def cjk_lines(t):
        return sum(1 for line in t.splitlines()
                   if any('\u4e00' <= ch <= '\u9fff' for ch in line))
    ca, cb = cjk_lines(text_a), cjk_lines(text_b)
    la, lb = max(1, len(text_a.splitlines())), max(1, len(text_b.splitlines()))
    ra, rb = ca / la, cb / lb
    if abs(ra - rb) > 0.25 and max(ra, rb) > 0.10:
        return _result(False, [
            "PRECONDITION FAIL: anchors look like translated copies (CJK line ratio %.2f vs %.2f)." % (ra, rb),
            "cross-copy compares raw text and needs byte-identical anchors; use identical source files",
            "or an index-by-index semantic check instead."])
    def rows(t):
        return set(line.rstrip() for line in t.splitlines() if line.startswith(prefix))
    a, b = rows(text_a), rows(text_b)
    findings = ["row missing from copy B: " + r[:110] for r in sorted(a - b)]
    findings += ["row missing from copy A: " + r[:110] for r in sorted(b - a)]
    if len(findings) > 15:
        findings = findings[:15] + ["... and %d more row differences (truncated)" % (len(findings) - 15)]
    return _result(not findings, findings)


# ---- py-compile: a maintenance script must parse before it stages any write ----
def py_compile_check(text, name):
    """Compile with cfile in a temp dir. A CJK literal closed early by a stray
    ASCII quote is a SyntaxError that appears only at compile time, and the
    temp cfile keeps the check from polluting the tree it inspects.
    """
    path = None
    try:
        import py_compile as _pc
        fd, path = tempfile.mkstemp(suffix=".py")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        _pc.compile(path, cfile=path + "c", doraise=True)
        return _result(True, [])
    except Exception as exc:
        return _result(False, ["%s: %s" % (name, str(exc)[:120])])
    finally:
        for p in (path, (path + "c") if path else None):
            if not p:
                continue
            try:
                os.remove(p)
            except OSError:
                pass


# ---- json-patch-table: a hand-written JSON patch/anchor table ----
# v8.0 [236]: an unguarded machine-readable data file is a blind spot.
# Guard a replace-pairs table: parseable JSON, exact key set on every record,
# and each old anchor occurring exactly once in its target file.
_PATCH_DEFAULT_KEYS = ("f", "o", "n")


def json_patch_table(table_text, targets_text, keys_text=""):
    """Validate a JSON replace-pairs table before applying it.

    table_text: the raw JSON of the table (a list of objects).
    targets_text: pipe-separated roots; a record's 'f' is resolved against
                  them in order (absolute paths used as-is).
    keys_text: comma-separated required key set; defaults to f,o,n.
    """
    required = tuple(k.strip() for k in keys_text.split(",") if k.strip()) or _PATCH_DEFAULT_KEYS
    want = set(required)
    findings = []
    try:
        data = json.loads(table_text)
    except Exception as exc:
        return _result(False, ["table is not valid JSON: " + str(exc)[:120]])
    if not isinstance(data, list):
        return _result(False, ["table root must be a list, got " + type(data).__name__])
    if not data:
        return _result(False, ["table has no records"])
    roots = [r for r in targets_text.split("|") if r.strip()]
    for i, rec in enumerate(data):
        if not isinstance(rec, dict):
            findings.append("record %d: not an object (%s)" % (i, type(rec).__name__))
            continue
        got = set(rec.keys())
        if got != want:
            findings.append("record %d: keys %s != required %s" % (
                i, sorted(got), sorted(want)))
            continue
        f, o, n = rec.get("f"), rec.get("o"), rec.get("n")
        if not isinstance(f, str) or not f:
            findings.append("record %d: 'f' must be a non-empty path" % i)
            continue
        if not isinstance(o, str) or not o:
            findings.append("record %d: 'o' must be a non-empty anchor" % i)
            continue
        if not isinstance(n, str):
            findings.append("record %d: 'n' must be a string" % i)
            continue
        if o == n:
            findings.append("record %d: no-op (o == n)" % i)
        resolved = f if os.path.isabs(f) else next(
            (os.path.join(r, f) for r in roots if os.path.isfile(os.path.join(r, f))), "")
        if not resolved or not os.path.isfile(resolved):
            findings.append("record %d: target not found: %s" % (i, f))
            continue
        try:
            content = _read(resolved)
        except Exception as exc:
            findings.append("record %d: cannot read %s: %s" % (i, f, str(exc)[:80]))
            continue
        count = content.count(o)
        if count != 1:
            findings.append("record %d: anchor occurs %d times in %s (want exactly 1): %s" % (
                i, count, f, repr(o[:60])))
    return _result(not findings, findings)


# ---- recurrence: count a trap; second hit forces promotion ----
def recurrence(ledger, hit=None, show=False, promote=None):
    try:
        data = json.loads(_read(ledger))
    except Exception:
        data = {"hits": {}, "promoted": {}}
    hits = data.setdefault("hits", {})
    promoted = data.setdefault("promoted", {})
    status = "OK"
    if hit:
        hits[hit] = hits.get(hit, 0) + 1
        status = "MUST_PROMOTE" if hits[hit] >= 2 and not promoted.get(hit) else "TRACKED"
    if promote:
        promoted[promote] = True
        status = "PROMOTED"
    if hit or promote:
        with open(ledger, "w", encoding="utf-8") as fh:
            json.dump(data, fh, sort_keys=True, indent=2)
    if show:
        for k in sorted(hits):
            print("  %-28s hits=%d promoted=%s" % (k, hits[k], bool(promoted.get(k))))
        print(status)
    return {"ok": status != "MUST_PROMOTE", "findings": [status]}


# ---- self-test: each guard must go red on a bad case and green on a good one ----
def self_test():
    cases = []

    def check(name, ok):
        cases.append((name, bool(ok)))

    d = tempfile.mkdtemp(prefix="hrg-selftest-")
    good = os.path.join(d, "good.txt")
    bad = os.path.join(d, "bad.txt")
    led = os.path.join(d, "ledger.json")

    with open(good, "w", encoding="utf-8") as f:
        f.write("npm run gate > gate.log 2>&1\necho GATE_EXIT=$?\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("npm run gate | tee gate.log | tail -60\necho GATE_EXIT=$?\n")
    check("gate-exit green", gate_exit(_read(good))["ok"])
    check("gate-exit red", not gate_exit(_read(bad))["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("className=\"bg-success text-success-hover\"")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("className=\"bg-positive text-positive\"")
    check("palette green", palette(_read(good), "bg-success,text-success-hover")["ok"])
    check("palette red", not palette(_read(bad), "bg-success,text-success-hover")["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("my_fn=owner=X/owner=U\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("my_fn=owner=X/owner=U anon=X authenticated=X\n")
    check("acl green", acl(_read(good), "my_fn", "anon,authenticated")["ok"])
    check("acl red", not acl(_read(bad), "my_fn", "anon,authenticated")["ok"])

    payload = base64.b64encode("hello world".encode("utf-8")).decode("ascii")
    with open(good, "w", encoding="utf-8") as f:
        f.write(payload + "\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write(payload + "!!\n")  # illegal chars break validate=True
    check("b64 green", b64(_read(good))["ok"])
    check("b64 red", not b64(_read(bad))["ok"])

    # producer declares the fields; consumer only lists what it maps (no re-declaration)
    with open(good, "w", encoding="utf-8") as f:
        f.write("interface Args { p_org_id; p_asin; p_source_url; }\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("builder maps: p_org_id\n")
    check("seam green", seam(_read(good), _read(good))["ok"])
    check("seam red", not seam(_read(good), _read(bad))["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("select owner_id from memberships where p_owner_id = $1")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("select owner_id from memberships where p_user_id = $1")
    check("catalog green", catalog(_read(good), "owner_id,org_id")["ok"])
    check("catalog red", not catalog(_read(bad), "owner_id,org_id")["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("https://www.example.com/dp/B0ABCDEFGH\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("https://www.example.com/checkpoint/verify?token=abc\n")
    check("checkpoint green", checkpoint(_read(good))["ok"])
    check("checkpoint red", not checkpoint(_read(bad))["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write('<div id="corePrice_feature_div"><span class="a-text-strike">$22</span></div>')
    with open(bad, "w", encoding="utf-8") as f:
        f.write('<div id="corePrice_feature_div"><span>$8</span></div>\n'
                '<div id="recs"><span class="a-text-strike">$22</span></div>')
    check("dom-scope green", dom_scope(_read(good), "corePrice_feature_div", "a-text-strike")["ok"])
    check("dom-scope red", not dom_scope(_read(bad), "corePrice_feature_div", "a-text-strike")["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("import json\nprint(json.dumps({'ok': 1}))\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("print(json.dumps({'ok': 1}))\n")
    check("imports green", imports(_read(good))["ok"])
    check("imports red", not imports(_read(bad))["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("python scripts/run.py --check\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("python -S scripts/run.py --check\n")
    check("cmd-text green", cmd_text(_read(good))["ok"])
    check("cmd-text red", not cmd_text(_read(bad))["ok"])

    dist_good = os.path.join(d, "dist-good")
    dist_bad = os.path.join(d, "dist-bad")
    man = os.path.join(d, "manifest.txt")
    os.makedirs(dist_good, exist_ok=True)
    os.makedirs(dist_bad, exist_ok=True)
    with open(os.path.join(dist_good, "data.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    with open(os.path.join(dist_bad, "data.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    with open(os.path.join(dist_bad, "stale.pyc"), "wb") as f:
        f.write(b"x")
    with open(man, "w", encoding="utf-8") as f:
        f.write("data.json\n")
    check("dist-files green", dist_files(dist_good, man)["ok"])
    check("dist-files red", not dist_files(dist_bad, man)["ok"])

    with open(led, "w", encoding="utf-8") as f:
        f.write("{}")
    s1 = recurrence(led, hit="gate_exit")["findings"][0]
    s2 = recurrence(led, hit="gate_exit")["findings"][0]
    check("recurrence first hit tracked", s1 == "TRACKED")
    check("recurrence second hit promotes", s2 == "MUST_PROMOTE")
    recurrence(led, promote="gate_exit")
    s3 = recurrence(led, hit="gate_exit")["findings"][0]
    check("recurrence promotion clears alarm", s3 == "TRACKED")

    with open(good, "w", encoding="utf-8") as f:
        f.write('CDRIVE_BULK_THRESHOLD = 500\nn = s.count("CDRIVE_BULK_THRESHOLD")\n')
    with open(bad, "w", encoding="utf-8") as f:
        f.write('CDRIVE_BULK_THRESHOLD = 500\nn = s.count("BULK_THRESHOLD")\n')
    check("token-count green", token_count(_read(good), "CDRIVE_BULK_THRESHOLD")["ok"])
    check("token-count red", not token_count(_read(bad), "BULK_THRESHOLD")["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write('ap.add_argument("cmd", choices=["a","b"])\nap.add_argument("--self-test", action="store_true")\n')
    with open(bad, "w", encoding="utf-8") as f:
        f.write('ap.add_argument("cmd", choices=["a","--self-test"])\nap.add_argument("--self-test", action="store_true")\n')
    check("argparse-choice green", argparse_choice(_read(good))["ok"])
    check("argparse-choice red", not argparse_choice(_read(bad))["ok"])

    with open(good, "w", encoding="utf-8") as f:
        f.write("| `scripts/a.py` | x |\n| `scripts/b.py` | y |\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("| `scripts/a.py` | x |\n")
    check("cross-copy green", cross_copy(_read(good), _read(good), "| `scripts/")["ok"])
    check("cross-copy red", not cross_copy(_read(good), _read(bad), "| `scripts/")["ok"])
    translated = "\u4e2d\u6587\u884c " + _read(good)
    pre = cross_copy(_read(good), translated, "| `scripts/")
    check("cross-copy refuses translated anchors with precondition",
          (not pre["ok"]) and any("PRECONDITION FAIL" in f for f in pre["findings"]))

    with open(good, "w", encoding="utf-8") as f:
        f.write("msg = 'ok'\nprint(msg)\n")
    with open(bad, "w", encoding="utf-8") as f:
        f.write('msg = "CJK"bad"quote"\n')
    check("py-compile green", py_compile_check(_read(good), "good.py")["ok"])
    check("py-compile red", not py_compile_check(_read(bad), "bad.py")["ok"])

    import tempfile as _tf
    _d = _tf.mkdtemp(prefix="hrg-patch-")
    _tdir = os.path.join(_d, "targets")
    os.makedirs(_tdir, exist_ok=True)
    _tf_path = os.path.join(_tdir, "doc.md")
    with open(_tf_path, "w", encoding="utf-8") as f:
        f.write("line one\nold-anchor-value here\nline three\n")
    _good_tbl = os.path.join(_d, "good.json")
    with open(_good_tbl, "w", encoding="utf-8") as f:
        json.dump([{"f": "doc.md", "o": "old-anchor-value", "n": "new-value"}], f)
    _bad_tbl = os.path.join(_d, "bad.json")
    with open(_bad_tbl, "w", encoding="utf-8") as f:
        json.dump([{"f": "doc.md", "o": "MISSING-ANCHOR", "n": "x"}], f)
    _typo_tbl = os.path.join(_d, "typo.json")
    with open(_typo_tbl, "w", encoding="utf-8") as f:
        bad_rec = {"f": "doc.md", "o": "old-anchor-value", "n": "x"}
        bad_rec.pop("n")
        json.dump([bad_rec], f)
    _broken_tbl = os.path.join(_d, "broken.json")
    with open(_broken_tbl, "w", encoding="utf-8") as f:
        f.write('[{"f":"doc.md","o":"a"b","n":"c"}]')
    check("json-patch-table green", json_patch_table(_read(_good_tbl), _tdir)["ok"])
    check("json-patch-table red missing anchor", not json_patch_table(_read(_bad_tbl), _tdir)["ok"])
    check("json-patch-table red key typo", not json_patch_table(_read(_typo_tbl), _tdir)["ok"])
    check("json-patch-table red broken json", not json_patch_table(_read(_broken_tbl), _tdir)["ok"])

    ok = all(v for _, v in cases)
    for name, v in cases:
        print(("  [OK] " if v else "  [FAIL] ") + name)
    print("%d/%d guards proved green AND red" % (sum(v for _, v in cases), len(cases)))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", choices=list(GUARDS))
    ap.add_argument("files", nargs="*")
    ap.add_argument("--allowed", default="")
    ap.add_argument("--columns", default="")
    ap.add_argument("--container", default="")
    ap.add_argument("--token", default="")
    ap.add_argument("--fn", default="")
    ap.add_argument("--forbid", default="anon,authenticated")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--hit")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--promote")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--prefix", default="")
    ap.add_argument("--evidence", default="")
    ap.add_argument("--targets", default="")
    ap.add_argument("--keys", default="")
    args = ap.parse_args()

    if args.self_test or args.cmd == "--self-test":
        return self_test()
    if args.list or args.cmd == "--list":
        print("Machine guards (run BEFORE the action):")
        for k, v in GUARDS.items():
            print("  %-12s %s" % (k, v))
        return 0

    cmd = args.cmd
    if cmd == "gate-exit":
        res = gate_exit(_read(args.files[0]))
    elif cmd == "palette":
        res = palette(_read(args.files[0]), args.allowed)
    elif cmd == "acl":
        res = acl(_read(args.files[0]), args.fn, args.forbid)
    elif cmd == "b64":
        res = b64(_read(args.files[0]))
    elif cmd == "seam":
        res = seam(_read(args.files[0]), _read(args.files[1]))
    elif cmd == "catalog":
        res = catalog(_read(args.files[0]), args.columns)
    elif cmd == "checkpoint":
        res = checkpoint(_read(args.files[0]))
    elif cmd == "dom-scope":
        res = dom_scope(_read(args.files[0]), args.container, args.token)
    elif cmd == "recurrence":
        res = recurrence(args.files[0], args.hit, args.show, args.promote)
    elif cmd == "imports":
        res = imports(_read(args.files[0]))
    elif cmd == "cmd-text":
        res = cmd_text(_read(args.files[0]), args.forbid)
    elif cmd == "dist-files":
        res = dist_files(args.files[0], args.manifest)
    elif cmd == "token-count":
        res = token_count(_read(args.files[0]), args.token)
    elif cmd == "argparse-choice":
        res = argparse_choice(_read(args.files[0]))
    elif cmd == "cross-copy":
        res = cross_copy(_read(args.files[0]), _read(args.files[1]), args.prefix)
    elif cmd == "py-compile":
        res = py_compile_check(_read(args.files[0]), args.files[0])
    elif cmd == "json-patch-table":
        res = json_patch_table(_read(args.files[0]), args.targets, args.keys)
    else:
        print("use --list / --self-test / one of: " + ", ".join(GUARDS))
        return 2

    # v7.0: a RED run is evidence too. Writing only on success let a failed
    # guard vanish when the evidence file was recreated for a retry, which
    # turned auto-capture into self-judgment ([235]). Always append a record;
    # preflight refuses to sign off until every RED is dispositioned.
    if args.evidence:
        rec = {"guard": cmd,
               "target": ",".join(os.path.basename(f) for f in args.files),
               "ok": bool(res["ok"]),
               "findings": list(res.get("findings", [])),
               "disposition": "",
               "ts": int(time.time())}
        with open(args.evidence, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    for f in res["findings"]:
        print("  " + f)
    print(("[OK] " if res["ok"] else "[FAIL] ") + cmd)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
