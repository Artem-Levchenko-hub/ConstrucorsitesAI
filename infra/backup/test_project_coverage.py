import gzip
import hashlib
import importlib.util
import io
import json
import sqlite3
import tarfile
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

spec = importlib.util.spec_from_file_location(
    "coverage_check", Path(__file__).with_name("project-coverage.py")
)
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)


class ProjectCoverage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dump = self.root / "dump.gz"
        self.key = "a" * 16
        self.owner = uuid4()
        self.native = uuid4()
        uid = uuid5(NAMESPACE_URL, "https://studio.dev.yleum.ru/a/" + self.key)
        self.pid = "73747564" + uid.hex[8:]
        self.sql()
        self.studio()
        self.repo(self.native)

    def sql(self, source="studio"):
        with gzip.open(self.dump, "wt", newline="\n") as f:
            f.write(
                "COPY public.projects (id, owner_id, slug, template, current_snapshot_id, source) FROM stdin;\n"
            )
            f.write(
                f"{self.pid}\t{self.owner}\tstudio-{self.key}\tmax_miniapp\t\\N\t{source}\n"
            )
            f.write(f"{self.native}\t{self.owner}\tnative\tother\t\\N\tnative\n\\.\n")

    def studio(self, present=True, damage=False):
        root = self.root / "studio"
        root.mkdir(exist_ok=True)
        for directory in ("config", "data"):
            (root / directory).mkdir(exist_ok=True)
        (root / "config/studio.env").write_bytes(b"fixture")
        (root / "source.tar").write_bytes(b"code")
        file = root / "data/studio.sqlite3"
        file.unlink(missing_ok=True)
        with closing(sqlite3.connect(file)) as db:
            db.executescript(
                "create table apps(id,owner);create table yleum_bindings(uid,owner);"
            )
            db.execute("insert into yleum_bindings values(1,?)", (self.owner.hex,))
            if present:
                db.execute("insert into apps values(?,1)", (self.key,))
            db.commit()
        manifest = root / "manifest.json"
        files = {
            p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*")
            if p.is_file() and p != manifest
        }
        manifest.write_text(
            json.dumps({"files": files, "counts": {"apps": int(present)}})
        )
        if damage:
            (root / "source.tar").write_bytes(b"broken")
        with tarfile.open(self.root / "studio.tgz", "w:gz") as t:
            t.add(root, arcname="studio")

    def repo(self, pid):
        with tarfile.open(self.root / "minio-data.tgz", "w:gz") as t:
            entry = tarfile.TarInfo(f"./projects/repos/{pid}.tar.gz/xl.meta")
            entry.size = 1
            t.addfile(entry, io.BytesIO(b"x"))

    def test_mixed_and_archived(self):
        for source in ("studio", "studio_archived"):
            self.sql(source)
            self.assertEqual(coverage.verify(self.root, self.dump), 1)

    def test_orphan_does_not_cover_missing_repo(self):
        self.repo(uuid4())
        with self.assertRaisesRegex(RuntimeError, "native"):
            coverage.verify(self.root, self.dump)

    def test_wrong_owner(self):
        self.owner = uuid4()
        self.sql()
        with self.assertRaisesRegex(RuntimeError, "owner"):
            coverage.verify(self.root, self.dump)

    def test_missing_studio(self):
        self.studio(False)
        with self.assertRaisesRegex(RuntimeError, "missing"):
            coverage.verify(self.root, self.dump)

    def test_invalid_studio_id(self):
        self.pid = str(uuid4())
        self.sql()
        with self.assertRaisesRegex(RuntimeError, "index"):
            coverage.verify(self.root, self.dump)

    def test_changed_source(self):
        self.studio(damage=True)
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            coverage.verify(self.root, self.dump)

    def test_missing_or_truncated_copy(self):
        for body in (b"", gzip.decompress(self.dump.read_bytes())[:-3]):
            self.dump.write_bytes(gzip.compress(body))
            with self.assertRaises(RuntimeError):
                coverage.verify(self.root, self.dump)
