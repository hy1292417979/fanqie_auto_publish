"""Reject personal commit identities and account-state files without reading secrets."""

import fnmatch
import subprocess
import sys

ANONYMOUS_NAME = b"Fanqie Maintainer"
ANONYMOUS_EMAIL = b"noreply@example.invalid"

# These original public GitHub identities were retained during anonymization.
# Their rewritten commit IDs are fixed; this does not allow new personal authors.
PUBLIC_LEGACY_COMMITS = {
    "645995f6d7a7ad7375ea4d0cb0da98a0990ad9cd",
    "70258c9042ebb34b3e627118dbdbb7d5cbfde72e",
    "8e00a4f4026bec88c44ac5c6fa6c705c4682386b",
}

PRIVATE_FILE_PATTERNS = (
    "state.json",
    "config.json",
    "storage_state*.json",
    "browser_state*.json",
    "playwright_state*.json",
    "cookie*.json",
    "*.cookies.json",
    "auth*.json",
    "credentials*.json",
    "*.credentials.json",
    "secrets*.json",
    "secrets*.yaml",
    "secrets*.yml",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "debug_*.png",
    "debug_*.jpg",
    "debug_*.jpeg",
)
EXAMPLE_ENV_FILES = {".env.example", ".env.sample", ".env.template"}
PRIVATE_ROOT_DIRS = {
    "batches",
    "replacement",
    "screenshots",
    "browser-profile",
    "browser_profile",
}


def reject(message):
    # Never include the rejected identity, file contents, or credential values.
    raise RuntimeError(message)


def git(*arguments):
    result = subprocess.run(
        ["git", *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    if result.returncode:
        reject("Git inspection failed; push/commit blocked for safety.")
    return result.stdout


def is_private_path(path):
    components = path.replace("\\", "/").lower().split("/")
    filename = components[-1]
    if ".auth" in components or components[0] in PRIVATE_ROOT_DIRS:
        return True
    if filename == ".env" or filename.startswith(".env."):
        return filename not in EXAMPLE_ENV_FILES
    return any(
        fnmatch.fnmatchcase(filename, pattern) for pattern in PRIVATE_FILE_PATTERNS
    )


def check_paths(encoded_paths):
    for raw_path in encoded_paths.split(b"\0"):
        if raw_path and is_private_path(raw_path.decode("utf-8", "surrogateescape")):
            reject("Account-state/private runtime file detected; blocked.")


def check_current_identity():
    expected = ANONYMOUS_NAME + b" <" + ANONYMOUS_EMAIL + b"> "
    for variable in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        if not git("var", variable).startswith(expected):
            reject("Use the repository's anonymous author AND committer identity.")


def check_commit(commit):
    identities = (
        git("show", "-s", "--no-show-signature", "--format=%an%x00%ae%x00%cn%x00%ce", commit)
        .rstrip(b"\r\n")
        .split(b"\0")
    )
    if len(identities) != 4:
        reject("Could not validate commit identity; blocked.")
    author_name, author_email, committer_name, committer_email = identities
    if commit not in PUBLIC_LEGACY_COMMITS and (
        author_name != ANONYMOUS_NAME
        or committer_name != ANONYMOUS_NAME
        or author_email != ANONYMOUS_EMAIL
        or committer_email != ANONYMOUS_EMAIL
    ):
        reject("Outgoing history contains a non-anonymous identity; blocked.")
    check_paths(git("ls-tree", "-r", "--name-only", "-z", commit))


def check_push(lines):
    checked = set()
    for line in lines:
        fields = line.split()
        if len(fields) != 4:
            reject("Unexpected pre-push input; blocked.")
        _, local_oid, _, remote_oid = fields
        if local_oid and set(local_oid) == {"0"}:
            continue
        object_type = git("cat-file", "-t", local_oid).strip()
        if object_type != b"commit":
            # Annotated tags can expose tagger identities or personal signatures.
            reject("Only commit refs/lightweight tags are allowed by this guard.")
        revisions = [local_oid]
        if remote_oid and set(remote_oid) != {"0"}:
            known_remote = subprocess.run(
                ["git", "cat-file", "-e", remote_oid + "^{commit}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if known_remote.returncode == 0:
                revisions.append("^" + remote_oid)
        for commit in git("rev-list", *revisions).decode("ascii").splitlines():
            if commit not in checked:
                check_commit(commit)
                checked.add(commit)


def main():
    if len(sys.argv) != 2:
        reject("Expected pre-commit or pre-push mode.")
    if sys.argv[1] == "pre-commit":
        check_current_identity()
        check_paths(
            git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
        )
    elif sys.argv[1] == "pre-push":
        check_push(sys.stdin)
    else:
        reject("Unknown privacy guard mode.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as error:
        print("Privacy guard: " + str(error), file=sys.stderr)
        sys.exit(1)
