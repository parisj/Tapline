"""MinIO storage service with content-addressed artifact storage."""

from __future__ import annotations

import base64
import hashlib
import io
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import urllib3
from minio import Minio
from minio.error import S3Error

from src.storage.models import ObjectRef, hash_to_key
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from src.storage.config import MinioConfig

logger = get_logger(__name__)


class ConflictError(Exception):
    """The object is not the version that was to be replaced."""


# S3 answers that say "try again", from AWS S3 and MinIO. Every other code, such as AccessDenied, stays the same
# until somebody changes the setup, so repeating the request only delays the failure.
_TRANSIENT_S3_CODES = frozenset(
    {
        "InternalError",
        "OperationAborted",
        "RequestTimeout",
        "ServiceUnavailable",
        "SlowDown",
        "SlowDownRead",
        "SlowDownWrite",
        "XMinioServerNotInitialized",
    },
)


def _is_transient(error: S3Error | urllib3.exceptions.HTTPError) -> bool:
    """Tell whether the same request can succeed a moment later."""
    return not isinstance(error, S3Error) or error.code in _TRANSIENT_S3_CODES


# A storage that accepts requests and never answers costs a full read timeout per attempt. No new attempt starts after
# this time, so that a task fails well before Kafka gives it to another worker (max.poll.interval.ms, 5 minutes).
_RETRY_FOR_SEC = 45.0


def _build_http_client(connect_timeout: float, read_timeout: float) -> urllib3.PoolManager:
    """Build an HTTP client with custom timeouts.

    Args:
        connect_timeout: Connection timeout in seconds
        read_timeout: Read timeout in seconds

    Returns:
        Configured urllib3 PoolManager

    """
    return urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=connect_timeout, read=read_timeout),
        maxsize=10,
        retries=urllib3.Retry(
            total=3,
            # A request that timed out has already waited read_timeout. Kafka consumers store between two polls and
            # leave their group after max.poll.interval.ms (5 minutes), so a hanging server must fail well before.
            read=1,
            backoff_factor=0.2,
            status_forcelist=[500, 502, 503, 504],
        ),
    )


class MinioStorageService:
    """MinIO storage service with content-addressed storage.

    Usage:
        service = MinioStorageService(config)

        # Store artifact (content-addressed)
        ref = service.store(data, bucket="artifacts", mime="application/octet-stream")

        # Retrieve by reference
        data = service.retrieve(ref)

        # Check existence by hash
        exists = service.exists("artifacts", content_hash)
    """

    def __init__(self, config: MinioConfig, http_client: urllib3.PoolManager | None = None) -> None:
        """Connect and create the missing buckets.

        Args:
            config: Address, credentials and bucket names
            http_client: Replaces the client that waits and retries as configured

        """
        self._config = config

        # Build HTTP client with custom timeouts
        http_client = http_client or _build_http_client(
            connect_timeout=config.connect_timeout,
            read_timeout=config.read_timeout,
        )

        self._http_client = http_client
        self._client = Minio(
            endpoint=config.endpoint,
            access_key=config.access_key,
            secret_key=config.secret_key,
            secure=config.secure,
            region=config.region,
            http_client=http_client,
        )
        self._ensure_buckets()

        logger.info(
            "MinioStorageService initialized: endpoint=%s, connect_timeout=%.1fs, read_timeout=%.1fs",
            config.endpoint,
            config.connect_timeout,
            config.read_timeout,
        )

    def _ensure_buckets(self) -> None:
        """Ensure required buckets exist."""
        buckets = [
            self._config.bucket_artifacts,
            self._config.bucket_inputs,
            self._config.bucket_aggregates,
            self._config.bucket_metric_values,
            self._config.bucket_audit,
        ]
        for bucket in buckets:
            if not self._client.bucket_exists(bucket):
                self._client.make_bucket(bucket)
                logger.info("Created bucket: %s", bucket)

    def store(
        self,
        data: bytes,
        bucket: str,
        *,
        mime: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> ObjectRef:
        """Store data with content-addressed key.

        If data with same hash already exists, returns reference
        to existing object (deduplication).

        Args:
            data: Binary data to store
            bucket: Target bucket name
            mime: MIME type
            metadata: Optional object metadata

        Returns:
            ObjectRef pointing to stored object

        """
        content_hash = hashlib.sha256(data).hexdigest()
        key = hash_to_key(content_hash, self._config.path_prefix_length)

        self._put_object_with_retry(
            bucket=bucket,
            key=key,
            data=data,
            mime=mime,
            metadata=metadata,
            skip_existing=True,
        )

        ref = ObjectRef(
            content_hash=content_hash,
            bucket=bucket,
            key=key,
            size=len(data),
            stored_at=datetime.now(),
        )

        logger.debug("Stored object: %s", ref.full_path)
        return ref

    def store_with_hash(
        self,
        data: bytes,
        content_hash: str,
        bucket: str,
        *,
        mime: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> ObjectRef:
        """Store data with pre-computed hash.

        Use when hash is already known (e.g., from event payload).

        Args:
            data: Binary data to store
            content_hash: Pre-computed SHA-256 hash
            bucket: Target bucket name
            mime: MIME type
            metadata: Optional object metadata

        Returns:
            ObjectRef pointing to stored object

        """
        # Verify hash matches
        actual_hash = hashlib.sha256(data).hexdigest()
        if actual_hash != content_hash:
            msg = f"Hash mismatch: expected {content_hash}, got {actual_hash}"
            raise ValueError(
                msg,
            )

        key = hash_to_key(content_hash, self._config.path_prefix_length)

        self._put_object_with_retry(
            bucket=bucket,
            key=key,
            data=data,
            mime=mime,
            metadata=metadata,
            skip_existing=True,
        )

        return ObjectRef(
            content_hash=content_hash,
            bucket=bucket,
            key=key,
            size=len(data),
            stored_at=datetime.now(),
        )

    def retrieve(self, ref: ObjectRef) -> bytes:
        """Retrieve data by ObjectRef.

        Args:
            ref: Object reference

        Returns:
            Binary data

        Raises:
            FileNotFoundError: If object doesn't exist

        """
        return self.retrieve_by_key(ref.bucket, ref.key)

    def retrieve_by_hash(self, bucket: str, content_hash: str) -> bytes:
        """Retrieve data by content hash.

        Args:
            bucket: Bucket name
            content_hash: SHA-256 content hash

        Returns:
            Binary data

        Raises:
            FileNotFoundError: If object doesn't exist

        """
        key = hash_to_key(content_hash, self._config.path_prefix_length)
        return self.retrieve_by_key(bucket, key)

    def retrieve_by_key(self, bucket: str, key: str) -> bytes:
        """Retrieve data by bucket and key.

        Args:
            bucket: Bucket name
            key: Object key

        Returns:
            Binary data

        Raises:
            FileNotFoundError: If object doesn't exist

        """
        return self.retrieve_with_etag(bucket, key)[0]

    def retrieve_with_etag(self, bucket: str, key: str) -> tuple[bytes, str]:
        """Retrieve data and the version of the object, for `store_if_unchanged`.

        Raises:
            FileNotFoundError: If object doesn't exist

        """
        try:
            response = self._client.get_object(bucket, key)
            try:
                return response.read(), response.headers.get("ETag", "").strip('"')
            finally:
                response.close()
                response.release_conn()
        except S3Error as e:
            if e.code == "NoSuchKey":
                msg = f"Object not found: {bucket}/{key}"
                raise FileNotFoundError(msg) from e
            raise

    def exists(self, bucket: str, content_hash: str) -> bool:
        """Check if object exists by content hash.

        Args:
            bucket: Bucket name
            content_hash: SHA-256 content hash

        Returns:
            True if object exists

        """
        key = hash_to_key(content_hash, self._config.path_prefix_length)
        return self.object_exists(bucket, key)

    def exists_ref(self, ref: ObjectRef) -> bool:
        """Check if object exists by reference.

        Args:
            ref: Object reference

        Returns:
            True if object exists

        """
        return self.object_exists(ref.bucket, ref.key)

    def delete(self, ref: ObjectRef) -> bool:
        """Delete object by reference.

        Args:
            ref: Object reference

        Returns:
            True if deleted, False if not found

        """
        try:
            self._client.remove_object(ref.bucket, ref.key)
            logger.debug("Deleted object: %s", ref.full_path)
            return True
        except S3Error as e:
            if e.code == "NoSuchKey":
                return False
            raise

    def get_object_info(self, ref: ObjectRef) -> dict[str, Any] | None:
        """Get object metadata.

        Args:
            ref: Object reference

        Returns:
            Object info dict or None if not found

        """
        try:
            stat = self._client.stat_object(ref.bucket, ref.key)
            return {
                "size": stat.size,
                "last_modified": stat.last_modified,
                "etag": stat.etag,
                "content_type": stat.content_type,
                "metadata": stat.metadata,
            }
        except S3Error as e:
            if e.code == "NoSuchKey":
                return None
            raise

    def iter_objects(
        self,
        bucket: str,
        prefix: str = "",
        limit: int | None = None,
        *,
        start_after: str | None = None,
        with_metadata: bool = False,
    ) -> Iterator[dict[str, Any]]:
        """Iterate over objects in bucket (memory-efficient), in the order of their keys.

        Args:
            bucket: Bucket name
            prefix: Key prefix filter
            limit: Maximum objects to yield (None = unlimited)
            start_after: Yield only what comes after this key; it need not exist
            with_metadata: Also yield the metadata, with names in lower case. Only MinIO lists it, from other storages
                it is empty.

        Yields:
            Object info dicts

        """
        objects = self._client.list_objects(
            bucket,
            prefix=prefix,
            recursive=True,
            start_after=start_after,
            include_user_meta=with_metadata,
        )
        for count, obj in enumerate(objects):
            if limit is not None and count >= limit:
                break
            found = {
                "key": obj.object_name,
                "size": obj.size,
                "last_modified": obj.last_modified,
                "etag": obj.etag,
            }
            if with_metadata:
                found["metadata"] = {name.lower(): value for name, value in (obj.metadata or {}).items()}
            yield found

    def list_folders(self, bucket: str, prefix: str = "") -> list[str]:
        """List the names between the prefix and the next slash. What is below them is not read.

        Args:
            bucket: Bucket name
            prefix: Empty, or a folder with its slash at the end

        """
        found = self._client.list_objects(bucket, prefix=prefix, recursive=False)
        return [obj.object_name[len(prefix) : -1] for obj in found if obj.is_dir and obj.object_name]

    def list_objects(
        self,
        bucket: str,
        prefix: str = "",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """List objects in bucket.

        For large buckets, prefer iter_objects() for memory efficiency.

        Args:
            bucket: Bucket name
            prefix: Key prefix filter
            limit: Maximum objects to return

        Returns:
            List of object info dicts

        """
        return list(self.iter_objects(bucket, prefix, limit))

    def remove(self, bucket: str, key: str) -> None:
        """Delete an object. One that does not exist counts as deleted."""
        self._client.remove_object(bucket, key)

    def read_lifecycle(self, bucket: str) -> bytes | None:
        """Return the lifecycle rules of a bucket as XML, or None if it has none.

        The client library knows only a part of what a rule can say and would drop the rest of the rules of others, so
        the text is passed on as it is.
        """
        try:
            answer = self._client._execute("GET", bucket, query_params={"lifecycle": ""})
        except S3Error as e:
            if e.code == "NoSuchLifecycleConfiguration":
                return None
            raise
        rules: bytes = answer.data
        return rules

    def write_lifecycle(self, bucket: str, rules: bytes | None) -> None:
        """Replace all lifecycle rules of a bucket, or remove them."""
        if rules is None:
            self._client.delete_bucket_lifecycle(bucket)
            return
        checksum = base64.b64encode(hashlib.md5(rules, usedforsecurity=False).digest()).decode()  # S3 demands MD5
        self._client._execute(
            "PUT",
            bucket,
            body=rules,
            headers={"Content-MD5": checksum},
            query_params={"lifecycle": ""},
        )

    def object_exists(self, bucket: str, key: str) -> bool:
        """Check if object exists by key."""
        try:
            self._client.stat_object(bucket, key)
            return True
        except S3Error as e:
            if e.code == "NoSuchKey":
                return False
            raise

    def _put_object_with_retry(
        self,
        bucket: str,
        key: str,
        data: bytes,
        mime: str,
        metadata: dict[str, str] | None = None,
        *,
        skip_existing: bool = False,
    ) -> None:
        """Put an object, repeating network errors and transient S3 errors.

        With `skip_existing`, an object that is already there is left as it is. The check is part of each attempt:
        it needs the network like the write does.

        Raises:
            S3Error: If storage refuses the object for good, on the first attempt
            RuntimeError: If every attempt failed with a transient error, or storage stayed silent for too long

        """
        last_error: S3Error | urllib3.exceptions.HTTPError | None = None
        give_up = time.monotonic() + _RETRY_FOR_SEC
        attempts = 0

        for attempt in range(self._config.max_retries):
            attempts += 1
            try:
                if skip_existing and self.object_exists(bucket, key):
                    logger.debug("Object already exists: %s/%s", bucket, key)
                    return
                self._client.put_object(
                    bucket_name=bucket,
                    object_name=key,
                    data=io.BytesIO(data),
                    length=len(data),
                    content_type=mime,
                    metadata=metadata,  # type: ignore[arg-type]
                )
                return
            except (S3Error, urllib3.exceptions.HTTPError) as e:
                if not _is_transient(e):
                    raise
                last_error = e
                logger.warning(
                    "Put object failed (attempt %d/%d): %s/%s - %s",
                    attempt + 1,
                    self._config.max_retries,
                    bucket,
                    key,
                    e,
                )
                if time.monotonic() >= give_up:
                    break
                if attempt < self._config.max_retries - 1:
                    time.sleep(self._config.retry_delay_sec * (attempt + 1))

        msg = f"Failed to store object after {attempts} attempt{'' if attempts == 1 else 's'}"
        raise RuntimeError(
            msg,
        ) from last_error

    def store_with_key(
        self,
        data: bytes,
        bucket: str,
        key: str,
        *,
        mime: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> None:
        """Store data with explicit key (no content-addressing).

        Use for deterministic keys like time-windowed data.

        Args:
            data: Binary data to store
            bucket: Target bucket name
            key: Object key
            mime: MIME type
            metadata: Optional object metadata

        """
        self._put_object_with_retry(
            bucket=bucket,
            key=key,
            data=data,
            mime=mime,
            metadata=metadata,
        )
        logger.debug("Stored object with key: %s/%s", bucket, key)

    def retrieve_piece(self, bucket: str, key: str, offset: int, length: int) -> tuple[bytes, str]:
        """Retrieve a part of an object and the version it belongs to, so that a large one is never held in memory.

        Raises:
            FileNotFoundError: If object doesn't exist

        """
        try:
            response = self._client.get_object(bucket, key, offset=offset, length=length)
            try:
                return response.read(), response.headers.get("ETag", "").strip('"')
            finally:
                response.close()
                response.release_conn()
        except S3Error as e:
            if e.code == "NoSuchKey":
                msg = f"Object not found: {bucket}/{key}"
                raise FileNotFoundError(msg) from e
            raise

    def store_if_unchanged(self, data: bytes, bucket: str, key: str, *, etag: str | None) -> str:
        """Store JSON in place of the given version of an object, or as a new object when the version is None.

        The storage compares and writes in one step, so of two writers only one succeeds. MinIO and AWS S3 can do this.
        minio-py cannot ask for it, so the request is made with a signed address.

        Returns:
            The new version

        Raises:
            ConflictError: There is another version. After an interrupted answer it can be the own one, so read again.
            RuntimeError: The storage did not take it

        """
        condition = {"If-None-Match": "*"} if etag is None else {"If-Match": f'"{etag}"'}
        url = self._client.get_presigned_url("PUT", bucket, key, expires=timedelta(minutes=5))
        try:
            response = self._http_client.request(
                "PUT", url, body=data, headers={"Content-Type": "application/json", **condition}
            )
        except urllib3.exceptions.HTTPError as error:
            # Without the original: its text has the signed address, which must not get into a log.
            msg = f"The storage did not take {bucket}/{key}: {type(error).__name__}"
            raise RuntimeError(msg) from None
        if response.status in {404, 409, 412}:  # gone, just being written, or another version
            msg = f"{bucket}/{key} was changed by someone else"
            raise ConflictError(msg)
        if response.status != 200:
            msg = f"The storage did not take {bucket}/{key}: status {response.status}"
            raise RuntimeError(msg)
        return response.headers.get("ETag", "").strip('"')

    @property
    def buckets(self) -> dict[str, str]:
        """Get configured bucket names."""
        return {
            "artifacts": self._config.bucket_artifacts,
            "inputs": self._config.bucket_inputs,
            "aggregates": self._config.bucket_aggregates,
            "metric-values": self._config.bucket_metric_values,
            "audit": self._config.bucket_audit,
        }
