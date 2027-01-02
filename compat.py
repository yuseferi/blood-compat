#!/usr/bin/env python3
"""Type-checks community Blood projects with several compiler releases and reports what broke.

Written in Python on purpose: a tool that tests Blood releases should not break with them.
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PROJECTS_URL = "https://raw.githubusercontent.com/neiii/awesome-blood/HEAD/projects.json"
RELEASES_URL = "https://github.com/anomalyco/blood/releases/download"
REPO = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:[/#?].*)?$")
SKIP_DIRS = {".git", ".blood", "node_modules", "vendor", "third_party", "templates"}
MANIFESTS = ("workspace.blood", "package.blood")

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"


def judge(code, output):
    """What one `blood check` says. Only a compiler verdict on source counts as a failure."""
    if code == 0:
        return PASS
    return FAIL if re.search(r"^\[\w+\] rejected ", output, re.M) else UNKNOWN


def first_error(output):
    for line in output.splitlines():
        if re.search(r"rejected |^error|^blood: |^timed out", line):
            return line.strip()
    return output.strip().splitlines()[-1] if output.strip() else ""


def verdict(statuses):
    """(kind, version) for a project's statuses, an ordered list of (version, status)."""
    known = [(v, s) for v, s in statuses if s != UNKNOWN]
    if not known or statuses[-1][1] == UNKNOWN:
        return "unknown", None
    if known[-1][1] == PASS:
        failed = [i for i, (_, s) in enumerate(known) if s == FAIL]
        return ("needs", known[failed[-1] + 1][0]) if failed else ("works", None)
    passed = [i for i, (_, s) in enumerate(known) if s == PASS]
    return ("broke", known[passed[-1] + 1][0]) if passed else ("fails", None)


def run(args, cwd, env, timeout):
    try:
        r = subprocess.run(args, cwd=cwd, env=env, timeout=timeout, text=True, errors="replace",
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout} s"


def clean_env(work, version, toolchain):
    """An environment with no tokens and a home of its own: the projects are strangers' code."""
    home = os.path.join(work, "home", version)
    os.makedirs(os.path.join(home, "tmp"), exist_ok=True)
    path = [toolchain] if toolchain else []
    return {
        "PATH": os.pathsep.join(path + ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]),
        "HOME": home,
        "TMPDIR": os.path.join(home, "tmp"),
        "LANG": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        # Use this compiler whatever version the project pins.
        "BLOOD_TOOLCHAIN": "local",
    }


def target():
    system = {"Darwin": "macos", "Linux": "linux"}.get(platform.system())
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64"}.get(platform.machine())
    if not system or not arch or (system, arch) == ("macos", "x86_64"):
        sys.exit(f"no Blood release for {platform.system()} {platform.machine()}")
    return f"{system}-{arch}"


def fetch(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def install(version, work):
    """Downloads a compiler release, checks its SHA-256, and returns the folder with `blood`."""
    into = os.path.join(work, "toolchains", version)
    if os.path.exists(os.path.join(into, "blood")):
        return into
    name = f"blood-{version}-{target()}.tar.gz"
    print(f"downloading {name}", file=sys.stderr)
    sums = fetch(f"{RELEASES_URL}/v{version}/SHA256SUMS.txt").decode()
    want = next((l.split()[0] for l in sums.splitlines() if l.split()[1:] and l.split()[1].lstrip("*") == name), None)
    data = fetch(f"{RELEASES_URL}/v{version}/{name}")
    if hashlib.sha256(data).hexdigest() != want:
        sys.exit(f"{name}: SHA-256 does not match SHA256SUMS.txt")
    part = into + ".part"
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    archive = os.path.join(part, name)
    with open(archive, "wb") as f:
        f.write(data)
    # `tar` keeps the file times that the bundled standard library's proof relies on.
    subprocess.run(["tar", "-xzf", archive, "-C", part], check=True)
    os.remove(archive)
    os.rename(part, into)
    return into


def find_root(src):
    """The shallowest folder with a manifest, preferring a workspace, or None."""
    found = []
    for folder, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel = os.path.relpath(folder, src)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        found += [(depth, i, rel) for i, m in enumerate(MANIFESTS) if m in files]
    return min(found)[2] if found else None


def pin_of(folder):
    for name in MANIFESTS:
        path = os.path.join(folder, name)
        if os.path.exists(path):
            with open(path, errors="replace") as f:
                m = re.search(r'^\s*toolchain:\s*"([^"]+)"', f.read(), re.M)
            if m:
                return m[1]
    return None


def check(folder, env, timeout):
    """`blood check`, once more after `blood pkg update` when the lock file is for another release."""
    code, out = run(["blood", "check"], folder, env, timeout)
    if code != 0 and re.search(r"package\.lock|blood pkg (update|lock)", out):
        updated, log = run(["blood", "pkg", "update"], folder, env, timeout)
        if updated != 0:
            return UNKNOWN, log
        code, out = run(["blood", "check"], folder, env, timeout)
    return judge(code, out), out


def test_project(repo, versions, toolchains, work, timeout):
    slug = repo.replace("/", "__")
    src = os.path.join(work, "src", slug)
    result = {"repo": repo, "commit": None, "pin": None, "runs": []}
    env = clean_env(work, "git", None)
    shutil.rmtree(src, ignore_errors=True)
    code, out = run(["git", "clone", "-q", "--depth", "1", f"https://github.com/{repo}", src], work, env, timeout)
    if code != 0:
        result["note"] = "could not clone: " + first_error(out)
        return result
    result["commit"] = run(["git", "rev-parse", "HEAD"], src, env, 30)[1].strip()
    root = find_root(src)
    if root is None:
        result["note"] = "no package.blood"
        return result
    result["pin"] = pin_of(os.path.join(src, root))
    for version in versions:
        copy = os.path.join(work, "build", version, slug)
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(src, copy, symlinks=True)
        status, out = check(os.path.join(copy, root), clean_env(work, version, toolchains[version]), timeout)
        result["runs"].append({"version": version, "status": status,
                               "error": "" if status == PASS else first_error(out).replace(work, "")})
        shutil.rmtree(copy, ignore_errors=True)
    return result


def repos_from(text):
    """GitHub `owner/name` pairs in an awesome-blood `projects.json`, or one per line."""
    try:
        urls = [p["url"] for p in json.loads(text)["projects"] if p.get("category") not in ("Articles", "Resources")]
    except ValueError:
        urls = [l if "://" in l else "https://github.com/" + l for l in text.split()]
    found = {}
    for url in urls:
        m = REPO.match(url)
        if m and m[1].lower() != "anomalyco":
            found.setdefault(f"{m[1]}/{m[2]}".lower(), f"{m[1]}/{m[2]}")
    return list(found.values())


def cell(text, limit=160):
    text = text if len(text) <= limit else text[:limit - 1] + "…"
    return "`" + text.replace("`", "'").replace("|", "\\|") + "`" if text else ""


def render(data):
    versions, groups = data["versions"], {}
    partial = {"works": [], "fails": []}
    for r in sorted(data["projects"], key=lambda r: r["repo"].lower()):
        results = {x["version"]: x["status"] for x in r["runs"]}
        statuses = [(v, results.get(v, UNKNOWN)) for v in versions]
        kind, version = verdict(statuses)
        # verdict() can detect changes across gaps. The "every version" rows need complete results.
        gaps = [v for v, status in statuses if status == UNKNOWN]
        if gaps and kind in partial:
            partial[kind].append((r, ", ".join(gaps)))
        else:
            groups.setdefault(kind, []).append((r, version))
    count = {k: len(groups.get(k, [])) for k in ("works", "broke", "needs", "fails", "unknown")}
    out = [f"# Blood compatibility report: {', '.join(versions)}", "",
           f"{len(data['projects'])} community projects, type-checked with `blood check` on {data['date']} ({data['target']}).", "",
           "A break means a project needs an update for the newer Blood, or that the release has a bug. "
           "Blood is pre-alpha and changes on purpose.", "",
           "| Result | Projects |", "|---|---|",
           f"| Pass on every version | {count['works']} |",
           f"| Broke with a newer version | {count['broke']} |",
           f"| Need a newer version | {count['needs']} |",
           f"| Fail on every version | {count['fails']} |",
           f"| Could not be judged | {count['unknown']} |"]
    partial_groups = [("Pass (partial coverage)", partial["works"]),
                      ("Fail (partial coverage)", partial["fails"])]
    out += [f"| {title} | {len(rows)} |" for title, rows in partial_groups if rows] + [""]

    def link(r):
        return f"[{r['repo']}](https://github.com/{r['repo']}/tree/{r['commit'] or 'HEAD'})"

    def error(r, version=None):
        runs = [x for x in r["runs"] if x["status"] != PASS and version in (None, x["version"])]
        return cell(runs[-1]["error"]) if runs else cell(r.get("note", ""))

    if count["broke"]:
        out += ["## Broke with a newer version", "", "| Project | Pins | Broke in | First error |", "|---|---|---|---|"]
        out += [f"| {link(r)} | {r['pin'] or '-'} | {v} | {error(r, v)} |" for r, v in groups["broke"]] + [""]
    if count["needs"]:
        out += ["## Need a newer version", "", "| Project | Pins | Works from |", "|---|---|---|"]
        out += [f"| {link(r)} | {r['pin'] or '-'} | {v} |" for r, v in groups["needs"]] + [""]
    for kind, title in (("fails", "Fail on every version"), ("unknown", "Could not be judged")):
        if count[kind]:
            out += [f"## {title}", "", "| Project | Pins | First error |", "|---|---|---|"]
            out += [f"| {link(r)} | {r['pin'] or '-'} | {error(r)} |" for r, _ in groups[kind]] + [""]
    for title, rows in partial_groups:
        if rows:
            out += [f"## {title}", "", "| Project | Pins | Unknown versions | First error |", "|---|---|---|---|"]
            out += [f"| {link(r)} | {r['pin'] or '-'} | {gaps} | {error(r)} |" for r, gaps in rows] + [""]
    if count["works"]:
        out += ["## Pass on every version", "", ", ".join(link(r) for r, _ in groups["works"]), ""]
    return "\n".join(out)


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("versions", nargs="*", help="Blood versions, oldest first, such as 0.0.21 0.0.22")
    p.add_argument("--projects", default=PROJECTS_URL, help="awesome-blood projects.json, or a file with one owner/name per line")
    p.add_argument("--only", help="test only repositories whose name contains this text")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--timeout", type=int, default=240, help="seconds for each command")
    p.add_argument("--work", default="work", help="folder for compilers, clones and caches")
    p.add_argument("--json", default="results.json")
    p.add_argument("--report", default="REPORT.md")
    p.add_argument("--render", action="store_true", help="only rewrite the report from --json")
    a = p.parse_args()
    if not a.render:
        if not a.versions or any(not re.fullmatch(r"\d+\.\d+\.\d+", v) for v in a.versions):
            p.error("give at least one version, such as 0.0.22")
        versions = sorted(set(a.versions), key=lambda v: tuple(map(int, v.split("."))))
        work = os.path.abspath(a.work)
        os.makedirs(work, exist_ok=True)
        if "://" in a.projects:
            text = fetch(a.projects).decode()
        else:
            with open(a.projects) as f:
                text = f.read()
        repos = [r for r in repos_from(text) if not a.only or a.only.lower() in r.lower()]
        toolchains = {v: install(v, work) for v in versions}

        def one(repo):
            r = test_project(repo, versions, toolchains, work, a.timeout)
            print(repo, " ".join(f"{x['version']}:{x['status']}" for x in r["runs"]) or r["note"], file=sys.stderr, flush=True)
            return r

        with ThreadPoolExecutor(a.jobs) as pool:
            results = list(pool.map(one, repos))
        data = {"versions": versions, "date": datetime.date.today().isoformat(), "target": target(), "projects": results}
        with open(a.json, "w") as f:
            json.dump(data, f, indent=1)
    with open(a.json) as f:
        report = render(json.load(f))
    with open(a.report, "w") as f:
        f.write(report)
    print(f"wrote {a.report}", file=sys.stderr)


if __name__ == "__main__":
    main()
