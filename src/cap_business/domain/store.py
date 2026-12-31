"""Pages and their versions, in a local Git repository (R-VER-01 to R-VER-04).

What HEAD contains is the truth. A change is built with Git plumbing on a private index and becomes
real with one atomic reference update: before it nothing changed, after it everything did. The files
next to `.git` are a readable copy, refreshed afterwards.
"""

import logging
import os
import subprocess
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cap_business.domain.errors import Conflict, Invalid, NotFound, Unavailable
from cap_business.domain.pages import (
    MAX_PAGES,
    check_html,
    check_slug,
    check_summary,
    page_title,
)
from cap_business.texts import t

log = logging.getLogger("cap_business.store")

ID_LENGTH = 12
_NO_BLOB = "0" * 40
_RESTORED = "Restored-From"


@dataclass(frozen=True)
class Version:
    id: str
    number: int
    timestamp: int
    summary: str
    blob: str | None  # None: this version deleted the page
    restored_from: str | None

    @property
    def deleted(self) -> bool:
        return self.blob is None

    @property
    def origin(self) -> str:
        return self.restored_from or self.id


@dataclass(frozen=True)
class Page:
    slug: str
    title: str
    versions: tuple[Version, ...]  # newest first

    @property
    def current(self) -> Version:
        return self.versions[0]

    @property
    def deleted(self) -> bool:
        return self.current.deleted

    @property
    def previous(self) -> Version | None:
        """Where "back to the previous version" leads.

        A restored version counts as its original: with two broken versions in a row, pressing the
        button again keeps going back instead of alternating between them.
        """
        origin = next((i for i, v in enumerate(self.versions) if v.id == self.current.origin), 0)
        older = self.versions[origin + 1 :]
        return next((v for v in older if v.blob and v.blob != self.current.blob), None)

    def version(self, version_id: str) -> Version:
        found = next((v for v in self.versions if v.id == version_id), None)
        if found is None:
            raise NotFound("version.unknown", version=version_id[:40])
        return found


class PageStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._git_dir = folder / ".git"
        self._lock = threading.RLock()
        self._cache: tuple[str | None, dict[str, Page]] | None = None

    # --- Start ---------------------------------------------------------------------------------

    def initialize(self, slug: str, content: str, summary: str) -> bool:
        """Create the repository and the welcome page only in an empty folder (R-DOCK-03)."""
        self.folder.mkdir(exist_ok=True)
        if any(self.folder.iterdir()):
            return False
        self._git("init", "--quiet", "--initial-branch=main")
        self.create(slug, content, summary)
        return True

    @property
    def available(self) -> bool:
        return self._git_dir.is_dir() and self._run("rev-parse", "--git-dir").returncode == 0

    # --- Read ----------------------------------------------------------------------------------

    def all(self) -> dict[str, Page]:
        """Every page that ever existed, deleted ones included, sorted by name."""
        with self._lock:
            if not self.available:
                raise Unavailable("pages.no_history")
            head = self._head()
            if self._cache is None or self._cache[0] != head:
                self._cache = (head, self._load() if head else {})
            return self._cache[1]

    def get(self, slug: str) -> Page:
        page = self.all().get(slug)
        if page is None:
            raise NotFound("page.unknown", slug=check_slug(slug))
        return page

    def read(self, slug: str, version_id: str | None = None) -> str:
        page = self.get(slug)
        version = page.version(version_id) if version_id else page.current
        if version.blob is None:
            raise NotFound("page.deleted", slug=slug)
        return self._blob(version.blob)

    # --- Write ---------------------------------------------------------------------------------

    def create(self, slug: str, content: str, summary: str) -> Version:
        raw, summary = check_html(content), check_summary(summary)
        check_slug(slug)
        with self._lock:
            page = self.all().get(slug)
            if page and not page.deleted:
                raise Conflict("page.exists", slug=slug)
            self._check_room()
            return self._commit(slug, raw, summary)

    def save(self, slug: str, content: str, summary: str, expected: str) -> Version:
        raw, summary = check_html(content), check_summary(summary)
        with self._lock:
            page = self._expect(slug, expected)
            if page.deleted:
                raise NotFound("page.deleted", slug=slug)
            if raw == self._blob_bytes(page.current.blob or ""):
                raise Invalid("page.unchanged")
            return self._commit(slug, raw, summary)

    def edit(
        self, slug: str, edits: Sequence[tuple[str, str]], summary: str, expected: str
    ) -> Version:
        """Exact replacements, applied in order, all or none (R-MCP-03)."""
        with self._lock:
            self._expect(slug, expected)
            content = self.read(slug)
            for old, new in edits:
                found = content.count(old) if old else 0
                if found != 1:
                    code = "edit.several" if found else "edit.not_found"
                    raise Invalid(code, count=found, text=old[:80])
                content = content.replace(old, new)
            return self.save(slug, content, summary, expected)

    def delete(self, slug: str, summary: str, expected: str) -> Version:
        summary = check_summary(summary)
        with self._lock:
            if self._expect(slug, expected).deleted:
                raise NotFound("page.deleted", slug=slug)
            return self._commit(slug, None, summary)

    def restore(self, slug: str, version_id: str, expected: str) -> Version:
        """Going back adds a version with the old content, history is never rewritten (R-VER-03).

        The old content is not checked again: going back must always work.
        """
        with self._lock:
            page = self._expect(slug, expected)
            target = page.version(version_id)
            if target.blob is None:
                raise Invalid("version.is_deletion")
            if target.blob == page.current.blob:
                raise Invalid("version.already_current")
            if page.deleted:
                self._check_room()
            summary = t("summary.restored", number=target.number)
            return self._commit(slug, self._blob_bytes(target.blob), summary, target.origin)

    def _expect(self, slug: str, expected: str) -> Page:
        page = self.get(slug)
        if page.current.id != expected:
            raise Conflict("version.conflict", version=page.current.id)
        return page

    def _check_room(self) -> None:
        if sum(not page.deleted for page in self.all().values()) >= MAX_PAGES:
            raise Invalid("page.too_many", max=MAX_PAGES)

    # --- Git -----------------------------------------------------------------------------------

    def _commit(
        self, slug: str, raw: bytes | None, summary: str, restored_from: str | None = None
    ) -> Version:
        self._keep_manual_edit(slug)
        self._record(slug, raw, summary, restored_from)
        self._refresh_copy(slug, raw)
        version = self.all()[slug].current
        log.info("page %s: version %s (%s)", slug, version.number, version.id)
        return version

    def _keep_manual_edit(self, slug: str) -> None:
        """A file edited by hand in the folder becomes a version before being replaced."""
        path = self._path(slug)
        if path.is_symlink() or not path.is_file():
            return
        found = path.read_bytes()
        page = self.all().get(slug)
        known = self._blob_bytes(page.current.blob) if page and page.current.blob else None
        # After a stop between the commit and the copy, the file is only an older version.
        if found == known or (page and self._hash(found) in {v.blob for v in page.versions}):
            return
        self._record(slug, found, t("summary.manual_edit"), None)

    def _record(
        self, slug: str, raw: bytes | None, summary: str, restored_from: str | None
    ) -> None:
        head = self._head()
        name = f"{slug}.html"
        with tempfile.TemporaryDirectory(prefix="cap-", dir=self._git_dir) as temporary:
            index = {"GIT_INDEX_FILE": str(Path(temporary) / "index")}
            if head:
                self._git("read-tree", head, env=index)
            if raw is None:
                self._git("update-index", "--force-remove", "--", name, env=index)
            else:
                blob = self._git("hash-object", "-w", "--stdin", data=raw).decode().strip()
                entry = f"100644,{blob},{name}"
                self._git("update-index", "--add", "--cacheinfo", entry, env=index)
            tree = self._git("write-tree", env=index).decode().strip()
        message = summary + (f"\n\n{_RESTORED}: {restored_from}" if restored_from else "") + "\n"
        parents = ("-p", head) if head else ()
        commit = self._git("commit-tree", tree, *parents, data=message.encode()).decode().strip()
        self._git("update-ref", "HEAD", commit, head or _NO_BLOB)

    def _refresh_copy(self, slug: str, raw: bytes | None) -> None:
        path = self._path(slug)
        try:
            if raw is None:
                path.unlink(missing_ok=True)
            else:
                write_atomic(path, raw)
        except OSError as error:
            log.warning("page %s is saved, its readable copy is not: %s", slug, error)
        self._run("read-tree", "HEAD")

    def _load(self) -> dict[str, Page]:
        # One record per commit: \x1e id \x1f date \x1f summary \x1f origin \x1f raw changes
        layout = f"%x1e%H%x1f%ct%x1f%s%x1f%(trailers:key={_RESTORED},valueonly)%x1f"
        output = self._git(
            "log", "--reverse", "--raw", "--no-abbrev", "--no-renames", f"--format={layout}", "HEAD"
        ).decode("utf-8", "replace")
        history: dict[str, list[Version]] = {}
        for record in output.split("\x1e")[1:]:
            commit, date, summary, origin, changes = record.split("\x1f", 4)
            for line in changes.strip().splitlines():
                meta, _, name = line.partition("\t")
                slug = name.removesuffix(".html")
                if not meta.startswith(":") or slug == name or not is_slug(slug):
                    continue
                blob = meta.split()[3]
                versions = history.setdefault(slug, [])
                versions.append(
                    Version(
                        id=commit[:ID_LENGTH],
                        number=len(versions) + 1,
                        timestamp=int(date),
                        summary=summary,
                        blob=None if blob == _NO_BLOB else blob,
                        restored_from=origin.strip() or None,
                    )
                )
        pages = {}
        for slug, versions in sorted(history.items()):
            last = next((v.blob for v in reversed(versions) if v.blob), None)
            title = page_title(self._blob(last), slug) if last else slug
            pages[slug] = Page(slug, title, tuple(reversed(versions)))
        return pages

    def _head(self) -> str | None:
        found = self._run("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        return found.stdout.decode().strip() or None

    def _hash(self, raw: bytes) -> str:
        return self._git("hash-object", "--stdin", data=raw).decode().strip()

    def _blob_bytes(self, blob: str) -> bytes:
        return self._git("cat-file", "blob", blob)

    def _blob(self, blob: str) -> str:
        return self._blob_bytes(blob).decode("utf-8", "replace")

    def _path(self, slug: str) -> Path:
        return self.folder / f"{slug}.html"

    def _git(self, *args: str, data: bytes = b"", env: dict[str, str] | None = None) -> bytes:
        done = self._run(*args, data=data, env=env)
        if done.returncode != 0:
            log.error("git %s: %s", args[0], done.stderr.decode("utf-8", "replace").strip())
            raise Unavailable("pages.git_failed")
        return done.stdout

    def _run(
        self, *args: str, data: bytes = b"", env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        # The folders are named explicitly: Git never looks for a repository in a parent folder.
        command = [
            "git",
            f"--git-dir={self._git_dir}",
            f"--work-tree={self.folder}",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.quotePath=false",
            *args,
        ]
        identity = {"NAME": "Cap Business", "EMAIL": "cap-business@localhost"}
        variables = {
            "PATH": os.environ.get("PATH", os.defpath),
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            **{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in identity.items()},
            **(env or {}),
        }
        return subprocess.run(  # noqa: S603 - arguments as a list, never through a shell
            command, input=data, env=variables, capture_output=True, timeout=30, check=False
        )


def is_slug(text: str) -> bool:
    try:
        check_slug(text)
    except Invalid:
        return False
    return True


def write_atomic(path: Path, raw: bytes) -> None:
    """The file holds either the old or the new content, even after a power cut."""
    descriptor, temporary = tempfile.mkstemp(prefix=".cap-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)
