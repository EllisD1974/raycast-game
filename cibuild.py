"""`uv run ci-build`: runs the Build workflow on GitHub on main, waits for it and downloads what it built into dist/ci/.

Both of its artifacts (BOP-windows-<version>-<run>.zip and BOP-linux-<version>-<run>.tar.gz) are saved as the files
themselves. Needs the GitHub CLI (gh), logged in (gh auth login). `uv run ci-build --no-tests` skips the tests before
building; `uv run ci-build --ref v0.8b` builds another branch or tag.

`uv run ci-download`: downloads the artifacts of the most recent Build run that succeeded (on any branch, or on the one
given with --ref) into dist/ci/, without starting a new one.
"""
import argparse
import json
import os
import subprocess
import sys
import time

import version

WORKFLOW = "build.yml"
OUT_DIR = os.path.join(version.ROOT, "dist", "ci")


def gh(*args):
    """Runs gh in the repo and returns what it printed, stopping on an error."""
    done = subprocess.run(["gh", *args], cwd=version.ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(f"gh {' '.join(args)} failed:\n{done.stderr.strip()}")
    return done.stdout


def dispatched_run_ids(ref):
    runs = json.loads(gh("run", "list", "--workflow", WORKFLOW, "--branch", ref, "--event", "workflow_dispatch",
                         "--limit", "20", "--json", "databaseId"))
    return {run["databaseId"] for run in runs}


def start_run(ref, run_tests):
    """Starts the workflow and returns the new run's id (gh workflow run does not print it, so it waits for it)."""
    before = dispatched_run_ids(ref)
    gh("workflow", "run", WORKFLOW, "--ref", ref, "-f", f"run_tests={str(run_tests).lower()}")
    for _ in range(30):
        new = dispatched_run_ids(ref) - before
        if new:
            return max(new)
        time.sleep(2)
    sys.exit("The run was started but did not show up in gh run list")


def download_artifacts(run_id):
    """Saves every artifact of the run into dist/ci/ under its own name. The workflow uploads them unzipped
    (archive: false), so what the API hands back is the file itself."""
    artifacts = json.loads(gh("api", f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/artifacts"))["artifacts"]
    if not artifacts:
        sys.exit(f"Run {run_id} has no artifacts")
    if any(artifact["expired"] for artifact in artifacts):
        sys.exit(f"Run {run_id}'s artifacts have expired (they are kept 30 days)")
    os.makedirs(OUT_DIR, exist_ok=True)
    for artifact in artifacts:
        path = os.path.join(OUT_DIR, artifact["name"])
        print(f"Downloading {artifact['name']} ({artifact['size_in_bytes'] / 1e6:.1f} MB)")
        with open(path, "wb") as file:
            done = subprocess.run(["gh", "api", f"repos/{{owner}}/{{repo}}/actions/artifacts/{artifact['id']}/zip"],
                                  cwd=version.ROOT, stdout=file)
        if done.returncode != 0:
            os.remove(path)
            sys.exit(f"Downloading {artifact['name']} failed")
        print(f"  -> {path}")


def main():
    parser = argparse.ArgumentParser(prog="uv run ci-build", description=__doc__.splitlines()[0])
    parser.add_argument("--ref", default="main", help="branch or tag to build (default: main)")
    parser.add_argument("--no-tests", action="store_true", help="skip the tests before building")
    options = parser.parse_args()

    run_id = start_run(options.ref, not options.no_tests)
    print(f"Started run {run_id} of {WORKFLOW} on {options.ref}")
    # gh run watch shows the jobs as they go; --exit-status makes it fail when the run does
    if subprocess.run(["gh", "run", "watch", str(run_id), "--exit-status", "--interval", "10"],
                      cwd=version.ROOT).returncode != 0:
        sys.exit(f"Run {run_id} failed: gh run view {run_id} --log-failed")
    download_artifacts(run_id)


def download_latest():
    parser = argparse.ArgumentParser(prog="uv run ci-download",
                                     description="downloads what the latest successful Build run built into dist/ci/")
    parser.add_argument("--ref", help="only look at runs of this branch or tag (default: any)")
    options = parser.parse_args()

    branch = ["--branch", options.ref] if options.ref else []
    runs = json.loads(gh("run", "list", "--workflow", WORKFLOW, "--status", "success", *branch, "--limit", "1",
                         "--json", "databaseId,headBranch,createdAt"))
    if not runs:
        sys.exit(f"No {WORKFLOW} run has succeeded" + (f" on {options.ref}" if options.ref else ""))
    run = runs[0]
    print(f"Latest successful run: {run['databaseId']} on {run['headBranch']} ({run['createdAt']})")
    download_artifacts(run["databaseId"])


if __name__ == "__main__":
    main()
