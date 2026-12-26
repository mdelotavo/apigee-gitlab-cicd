"""Print a GitLab child pipeline as JSON (valid YAML). Never deploy locally."""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

IMAGE = "darumatic/apigee-cicd:0.59.0"
STAGES = {
    "targetservers": "config", "caches": "config", "keyvaluemaps": "config",
    "sharedflows": "flows", "apis": "proxies", "apiproducts": "products",
}


def git(*args):
    return subprocess.check_output(["git", *args]).decode("utf-8")


def changed_files():
    # A shallow boundary must not turn an ordinary commit into a full sync.
    parents = [line for line in git("cat-file", "-p", "HEAD").split("\n\n", 1)[0].splitlines()
               if line.startswith("parent ")]
    if not parents:
        return set(git("ls-tree", "-rz", "--name-only", "HEAD").split("\0"))
    parent = parents[0].split()[1]
    return set(git("diff", "--no-renames", "--name-only", "-z", parent, "HEAD").split("\0"))


def valid(value):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", value):
        raise ValueError(f"Invalid resource or environment name: {value!r}")
    return value


def csv(value):
    return {valid(item.strip()) for item in value.split(",")}


def resources(paths):
    for path in paths:
        parts = path.split("/")
        if len(parts) >= 4 and parts[0] == "api-proxies" and parts[2] == "apiproxy":
            yield "apis", parts[1], ""
        elif len(parts) == 2 and parts[0] == "sharedflows" and path.endswith(".zip"):
            yield "sharedflows", parts[1][:-4], ""
        elif len(parts) == 2 and parts[0] == "apiproducts" and path.endswith(".json"):
            yield "apiproducts", parts[1][:-5], ""
        elif len(parts) == 4 and parts[0] == "environments" and path.endswith(".json"):
            if STAGES.get(parts[2]) == "config":
                yield parts[2], parts[3][:-5], parts[1]


def command(kind, name, env):
    if kind == "apis":
        return ["apigee", "apis", "deploy", "-e", env, "-n", name, "-d", f"api-proxies/{name}", "--seamless-deploy"]
    if kind == "sharedflows":
        path = f"sharedflows/{name}.zip"
        with ZipFile(path) as bundle:
            if not any(p.startswith("sharedflowbundle/") and p.endswith(".xml") for p in bundle.namelist()):
                raise ValueError(f"{path}: expected sharedflowbundle/ with XML")
        return ["apigee", kind, "deploy", "-e", env, "-n", name, "-f", path]

    path = Path(f"environments/{env}/{kind}/{name}.json" if env else f"{kind}/{name}.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("name") != name:
        raise ValueError(f"{path}: JSON name must match filename")
    if kind == "keyvaluemaps" and not isinstance(data.get("entry"), list):
        raise ValueError(f"{path}: expected an entry array")
    return ["apigee", kind, "push", "-f", path.as_posix()] + (["-e", env] if env else [])


def generate(options):
    mode = options.get("SYNC_MODE", "changed")
    types = csv(options.get("RESOURCES", "apis"))
    if types == {"all"}:
        types = set(STAGES)
    names = csv(options["NAMES"]) if options.get("NAMES") else set()
    envs = csv(options.get("ENVIRONMENTS", "test"))
    lint = options.get("LINT_PROXIES", "true")
    if mode not in {"changed", "selected", "full"} or types - STAGES.keys() or lint not in {"true", "false"}:
        raise ValueError("Invalid SYNC_MODE, RESOURCES or LINT_PROXIES")
    if mode == "selected" and not names:
        raise ValueError("Selected mode requires NAMES")

    tracked = set(resources(git("ls-files", "-z").split("\0")))
    if mode == "changed":
        tracked &= set(resources(changed_files()))

    child = {"default": {"image": IMAGE}, "stages": ["lint", "config", "flows", "proxies", "products"]}
    found = set()
    for kind, name, scope in sorted(tracked):
        if kind not in types or (names and name not in names) or (scope and scope not in envs):
            continue
        valid(name)
        found.add(name)
        if kind == "apis" and lint == "true":
            child[f"lint {name}"] = {"stage": "lint", "script": [f"apigeelint -s api-proxies/{name}/apiproxy"]}
        targets = [scope] if scope or kind == "apiproducts" else sorted(envs)
        for env in targets:
            label = f"{kind} {name} ({env or 'organisation'})"
            job = {
                "stage": STAGES[kind],
                "resource_group": f"{kind}/{name}/{env or 'organisation'}",
                "script": [
                    'test -n "$APIGEE_ORG" && test -n "$APIGEE_USERNAME" && test -n "$APIGEE_PASSWORD" || exit 1',
                    "APIGEE_CLI_ENABLE_SSL_VERIFY=true " + shlex.join(command(kind, name, env)),
                ],
            }
            if env:
                job["environment"] = env
            child[label] = job
    if mode != "changed" and names - found:
        raise ValueError(f"No matching resources for {sorted(names - found)}")
    if not found:
        child["No matching resources"] = {"stage": "lint", "script": ["echo No matching resources"]}
    return child


if __name__ == "__main__":
    try:
        pipeline = generate(os.environ)
    except (ValueError, OSError, BadZipFile, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot generate deployment plan: {error}")
    for label in pipeline:
        if label not in ("default", "stages"):
            print(label, file=sys.stderr)
    print(json.dumps(pipeline, indent=2))
