from types import SimpleNamespace
from uuid import uuid4

import pytest
from minio.error import S3Error

from yleum_api.services import repo
from yleum_api.services.repo import delete_repo


class Storage:
    def __init__(self) -> None:
        self.items: set[tuple[str, str, str | None]] = set()
        self.ignore = False
        self.error: str | None = None

    def list_objects(self, bucket, *, prefix, recursive, include_version):
        assert recursive and include_version
        if self.error:
            raise S3Error(None, self.error, "storage", None, None, None)
        for b, key, version in self.items:
            if b == bucket and key.startswith(prefix):
                yield SimpleNamespace(object_name=key, version_id=version)

    def remove_object(self, bucket, key, *, version_id):
        if not self.ignore:
            self.items.remove((bucket, key, version_id))


@pytest.fixture
def storage(monkeypatch):
    store = Storage()
    monkeypatch.setattr(repo, "get_minio_client", lambda: store)
    return store


def test_delete_only_exact_project_objects_including_versions(storage):
    project, other = uuid4(), uuid4()
    scopes = repo.project_object_scopes(project)
    assert len(scopes) == 8
    for bucket, prefix in scopes:
        key = prefix + ("nested/file" if prefix.endswith("/") else "")
        storage.items.update((bucket, key, v) for v in ("null", "earlier", "marker"))
    keep = {
        (bucket, key.replace(str(project), str(other)), version)
        for bucket, key, version in storage.items
    }
    keep.add((scopes[0][0], scopes[0][1] + ".backup", None))
    keep.add((repo.get_settings().minio_bucket_task_board, f"tasks/{project}/file", None))
    storage.items.update(keep)
    delete_repo(project)
    delete_repo(project)
    assert storage.items == keep


def test_refuse_unverified_removal_then_resume(storage):
    project = uuid4()
    storage.items.add((*repo.project_object_scopes(project)[0], None))
    storage.ignore = True
    with pytest.raises(RuntimeError, match="remain"):
        delete_repo(project)
    storage.ignore = False
    delete_repo(project)
    assert not storage.items


def test_optional_missing_bucket_is_safe_but_access_error_is_not(storage):
    storage.error = "NoSuchBucket"
    delete_repo(uuid4())
    storage.error = "AccessDenied"
    with pytest.raises(S3Error):
        delete_repo(uuid4())


def test_empty_scope_never_lists_a_bucket(storage):
    with pytest.raises(ValueError, match="UUID"):
        delete_repo("")
