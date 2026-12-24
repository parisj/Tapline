"""Bring results from before the readable keys to their new place.

    pixi run migrate-storage                 copy them
    pixi run migrate-storage --delete-old    copy them, and delete each old one once its copy is there

Before, the key of a metric document was only a hash, `ab/cd/<hash>`. The command can be interrupted and repeated: the
new key follows from the old object, so a copy that exists is not made again. Until it has run, the dashboard says that
older results are there. After that a mark in the bucket tells the dashboard that their copies are.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dotenv import load_dotenv
from minio.error import S3Error
from urllib3.exceptions import HTTPError

from src.storage.config import load_minio_config
from src.storage.metric_documents import MIME, Metric, document_key, is_old_folder, metadata_of
from src.storage.minio_service import MinioStorageService

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

BUCKETS = ("aggregates", "metric-values")

_OLD_KEY = re.compile(r"(?:[0-9a-f]{2}/)+[0-9a-f]{64}")
_MARK_FOLDER = "%layout"  # no processor is encoded like this
_MARK = f"{_MARK_FOLDER}/migrated.json"
_NAMES = ("processor_name", "processor_version", "metric_name")
_WORKERS = 8
_BATCH = 1000


def has_older_results(storage: MinioStorageService) -> bool:
    """Tell whether there are results that only `migrate-storage` makes visible."""
    return any(_has_unseen(storage, storage.buckets[bucket]) for bucket in BUCKETS)


def _has_unseen(storage: MinioStorageService, bucket: str) -> bool:
    folders = storage.list_folders(bucket)
    return _MARK_FOLDER not in folders and any(map(is_old_folder, folders))


def _old_keys(storage: MinioStorageService, bucket: str) -> Iterator[str]:
    for folder in filter(is_old_folder, storage.list_folders(bucket)):
        for found in storage.iter_objects(bucket, f"{folder}/"):
            if _OLD_KEY.fullmatch(found["key"]):
                yield found["key"]


def migrate(storage: MinioStorageService, *, delete_old: bool, say: Callable[[str], None]) -> None:
    """Copy all old objects to their new keys.

    Args:
        storage: The storage with the old and the new objects
        delete_old: Also delete every old object, after its copy was read back
        say: Gets one line of text at a time about what was done

    """
    for label in BUCKETS:
        bucket = storage.buckets[label]
        done: Counter[str] = Counter()

        def move(key: str, bucket: str = bucket) -> str:
            return _move(storage, bucket, key, delete_old=delete_old)

        with ThreadPoolExecutor(_WORKERS) as pool:
            for keys in batched(_old_keys(storage, bucket), _BATCH):
                done.update(pool.map(move, keys))
                say(f"{bucket}: {done.total()} old objects so far")

        if done["left"] or (done.total() and not delete_old):
            mark = json.dumps({"migrated_at": datetime.now(UTC).isoformat(), "objects": done.total()})
            storage.store_with_key(data=mark.encode(), bucket=bucket, key=_MARK, mime=MIME)
        else:
            storage.remove(bucket, _MARK)  # nothing old is left, so whatever old comes later is worth a hint
        say(_report(bucket, done, delete_old=delete_old))


def _move(storage: MinioStorageService, bucket: str, key: str, *, delete_old: bool) -> str:
    """Copy one object and return what happened: copied, present, left or gone."""
    try:
        data = storage.retrieve_by_key(bucket, key)
    except FileNotFoundError:  # deleted since the listing, for example by a lifecycle rule
        return "gone"
    document = _read(data)
    if document is None:
        return "left"
    new_key = document_key(Metric.of(document), document["window_start_unix"], key.rsplit("/", 1)[-1])
    is_there = storage.object_exists(bucket, new_key)
    if not is_there:
        storage.store_with_key(data=data, bucket=bucket, key=new_key, mime=MIME, metadata=metadata_of(document))
    if delete_old:
        if storage.retrieve_by_key(bucket, new_key) != data:
            msg = f"{bucket}/{new_key} is not a copy of {key}, so that one was not deleted"
            raise RuntimeError(msg)
        storage.remove(bucket, key)
    return "present" if is_there else "copied"


def _read(data: bytes) -> dict[str, Any] | None:
    """Return a document of a metric, or None if this is something else."""
    try:
        document = json.loads(data)
    except ValueError:
        return None
    if not isinstance(document, dict) or any(document.get(name) is None for name in _NAMES):
        return None
    try:
        document_key(Metric.of(document), document["window_start_unix"], "")
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return document


def _report(bucket: str, done: Counter[str], *, delete_old: bool) -> str:
    if not done:
        return f"{bucket}: no old objects."
    parts = [f"{done['copied']} copied", f"{done['present']} had a copy already"]
    if done["left"]:
        parts.append(f"{done['left']} left alone, because they do not say which metric and time they are about")
    if done["gone"]:
        parts.append(f"{done['gone']} disappeared meanwhile")
    kept = "The old ones are deleted" if delete_old else "The old ones are still there. --delete-old deletes them"
    return f"{bucket}: {', '.join(parts)}. {kept}."


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    parser = argparse.ArgumentParser(prog="migrate-storage", description="Copy older results to their new place.")
    parser.add_argument("--delete-old", action="store_true", help="delete each old object once its copy is there")
    arguments = parser.parse_args(argv)
    load_dotenv()
    try:
        storage = MinioStorageService(load_minio_config(Path("src/config/minio.toml")))
        migrate(storage, delete_old=arguments.delete_old, say=lambda line: print(line, flush=True))  # noqa: T201
    except (S3Error, HTTPError, RuntimeError, ValueError) as error:
        sys.stderr.write(f"Not finished: {error}\nNothing is lost. Run it again.\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
