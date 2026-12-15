"""The backend image runs as an unprivileged user and can start (roadmap P1-6).

Static checks of docker/backend.Dockerfile, so they run in CI's backend job
without Docker. The image itself was also built and started locally (alembic,
seed, uvicorn, `id` -> uid 10001) when this was written.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO_ROOT / "docker" / "backend.Dockerfile"


def _instructions(text=None):
    """(KEYWORD, args) pairs of the final build stage, continuation lines joined."""
    text = DOCKERFILE.read_text(encoding="utf-8") if text is None else text
    joined = re.sub(r"\\\s*\n", " ", text)
    pairs = []
    for line in joined.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        keyword, _, args = line.partition(" ")
        if keyword.upper() == "FROM":
            pairs = []
        pairs.append((keyword.upper(), args.strip()))
    return pairs


def _run_text(pairs):
    return "\n".join(args for keyword, args in pairs if keyword == "RUN")


def _final_user(pairs):
    users = [args for keyword, args in pairs if keyword == "USER"]
    assert users, "backend.Dockerfile has no USER: the container runs as root"
    return users[-1]


def test_final_stage_switches_to_a_numeric_non_root_user():
    user, _, group = _final_user(_instructions()).partition(":")
    assert user.isdigit(), "use a numeric UID so runAsNonRoot can verify it"
    assert int(user) != 0
    assert not group or (group.isdigit() and int(group) != 0)


def test_user_is_set_before_the_entrypoint_runs():
    keywords = [keyword for keyword, _ in _instructions()]
    assert "ENTRYPOINT" in keywords
    assert "USER" in keywords, "backend.Dockerfile has no USER: the container runs as root"
    last_user = len(keywords) - 1 - keywords[::-1].index("USER")
    assert last_user < keywords.index("ENTRYPOINT")
    assert "RUN" not in keywords[last_user:], "build steps after USER would run unprivileged"


def test_the_numeric_user_exists_in_the_image():
    pairs = _instructions()
    uid, _, gid = _final_user(pairs).partition(":")
    run = _run_text(pairs)
    assert re.search(rf"useradd\b[^\n]*--uid\s+{uid}\b", run), f"no useradd for uid {uid}"
    if gid:
        assert re.search(rf"groupadd\b[^\n]*--gid\s+{gid}\b", run), f"no groupadd for gid {gid}"


def test_only_runtime_state_directories_are_writable():
    run = _run_text(_instructions())
    chowned = set()
    for match in re.finditer(r"chown\s+(?:-R\s+)?\S+\s+([^&;\n]+)", run):
        chowned.update(match.group(1).split())
    assert chowned == {"/app/.qa", "/app/reports"}, chowned
    assert not re.search(r"chmod\s+(?:-R\s+)?[0-7]*7\s", run), "no world-writable paths"


def test_entrypoint_is_executable_and_listens_on_an_unprivileged_port():
    assert re.search(r"chmod\s+(?:0?755|\+x)\s+/app/entrypoint\.sh", _run_text(_instructions()))
    entrypoint = (REPO_ROOT / "backend" / "entrypoint.sh").read_text(encoding="utf-8")
    port = int(re.search(r"--port\s+(\d+)", entrypoint).group(1))
    assert port >= 1024, "a non-root user cannot bind a privileged port"
    exposed = [int(args.split("/")[0]) for keyword, args in _instructions() if keyword == "EXPOSE"]
    assert exposed == [port]


def _top_level_imports(path):
    found = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*(?:from|import)\s+([A-Za-z_]\w*)", line)
        if match:
            found.add(match.group(1))
    return found


def test_every_repository_package_the_backend_imports_is_copied():
    """The image could not start: phone masking and the a2b3c4d5e6f7 migration
    import the top-level ``domains`` package, which the image did not contain."""
    imported = set()
    for path in (REPO_ROOT / "backend").rglob("*.py"):
        if "tests" not in path.relative_to(REPO_ROOT / "backend").parts:
            imported |= _top_level_imports(path)
    # Top-level directories importable as (namespace) packages, e.g. domains/.
    repo_packages = {
        p.name for p in REPO_ROOT.iterdir()
        if p.is_dir() and p.name.isidentifier() and any(p.glob("*/*.py"))
    }
    needed = imported & repo_packages
    assert "domains" in needed, "the check no longer sees the domains import"
    copies = [args.split() for keyword, args in _instructions() if keyword == "COPY"]
    copied = {Path(parts[0]).name for parts in copies if len(parts) == 2 and not parts[0].startswith("--")}
    assert needed <= copied, f"backend imports {sorted(needed - copied)} but the image does not copy them"
