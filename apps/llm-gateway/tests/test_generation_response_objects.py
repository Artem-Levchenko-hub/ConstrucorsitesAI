"""Exact SDK boundary, with no server or credentials and no actual network."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from minio.error import S3Error

from yleum_gateway.services.generation_response_objects import PrivateObjects
from yleum_gateway.services.generation_response_store import CHUNK_BYTES, ResponseIndeterminate


def objects(client):
    value = object.__new__(PrivateObjects)
    value.client, value.bucket = client, "private-synthetic-only"
    return value


@pytest.mark.parametrize(
    "policy",
    [
        {},
        {"Statement": [{}]},
        {"Statement": [{"Effect": "Allow", "Principal": "*"}]},
    ],
)
async def test_any_public_or_unknown_policy_blocks_capture(policy):
    client = SimpleNamespace(
        bucket_exists=lambda _: True, get_bucket_policy=lambda _: json.dumps(policy)
    )
    with pytest.raises(ResponseIndeterminate):
        await objects(client).preflight()


async def test_policy_absence_is_explicit_and_other_sdk_denials_are_not_absence():
    for code in ("NoSuchBucketPolicy", "AccessDenied", "NoSuchBucket"):
        client = Mock()
        client.bucket_exists.return_value = True
        client.get_bucket_policy.side_effect = S3Error(
            code=code,
            message="synthetic",
            resource="synthetic",
            request_id="id",
            host_id="id",
            response=None,
        )
        if code == "NoSuchBucketPolicy":
            await objects(client).preflight()
        else:
            with pytest.raises(S3Error):
                await objects(client).preflight()
        client.make_bucket.assert_not_called()
        client.set_bucket_policy.assert_not_called()


@pytest.mark.parametrize(
    "body", [b"complete", b"x" * (CHUNK_BYTES + 1)], ids=["valid", "oversized-chunk"]
)
async def test_read_always_releases_sdk_connection_and_bounds_only_each_chunk(body):
    response = Mock(wraps=io.BytesIO(body))
    response.release_conn = Mock()
    client = SimpleNamespace(get_object=lambda *args: response)
    if len(body) <= CHUNK_BYTES:
        assert await objects(client).get("synthetic-key") == body
    else:
        with pytest.raises(ResponseIndeterminate):
            await objects(client).get("synthetic-key")
    response.close.assert_called_once()
    response.release_conn.assert_called_once()


@pytest.mark.parametrize(
    ("code", "status", "bucket_exists", "expected"),
    [
        ("NoSuchKey", 404, True, None),
        ("NoSuchKey", 404, False, S3Error),
        ("NoSuchKey", 404, TimeoutError("bucket lookup timed out"), TimeoutError),
        ("NoSuchKey", 403, True, S3Error),
        ("NoSuchBucket", 404, False, S3Error),
        ("AccessDenied", 403, True, S3Error),
        ("present", 200, True, ResponseIndeterminate),
        ("timeout", None, True, TimeoutError),
    ],
)
async def test_delete_requires_confirmed_absence_of_the_exact_key(
    code, status, bucket_exists, expected
):
    client = Mock()
    if isinstance(bucket_exists, Exception):
        client.bucket_exists.side_effect = bucket_exists
    else:
        client.bucket_exists.return_value = bucket_exists
    store = objects(client)
    key = "v1/owned/chunks/0-hash"
    if code == "timeout":
        client.stat_object.side_effect = TimeoutError("synthetic lookup timeout")
    elif code != "present":
        client.stat_object.side_effect = S3Error(
            code=code,
            message="synthetic",
            resource=key,
            request_id="id",
            host_id="id",
            response=SimpleNamespace(status=status),
        )
    if expected is None:
        await store.delete(key)
    else:
        with pytest.raises(expected):
            await store.delete(key)
    calls = [
        call.remove_object(store.bucket, key),
        call.stat_object(store.bucket, key),
    ]
    if code == "NoSuchKey" and status == 404:
        calls.append(call.bucket_exists(store.bucket))
    assert client.method_calls == calls
