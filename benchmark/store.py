"""Private file storage with owner isolation and a short, process-safe submit lock."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import os
import re
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from profiles.tls import gateway
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError

from . import dataset
from .types import TERMINAL, Draft, canonical, digest, uuid_text


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, data_root: Path | None = None) -> None:
        self.data_root = gateway.RUNTIME.parent if data_root is None else data_root
        if not self.data_root.is_absolute() or self.data_root.resolve(strict=True) != self.data_root or self.data_root.is_symlink():
            raise ContractError("KEY_REF_INVALID", "Benchmark data root must be canonical")
        gateway._private_dir(self.data_root, boundary=self.data_root.parent)
        self.root = self.data_root / "benchmark"

    def path(self, *parts: str) -> Path:
        if any(not isinstance(part, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part) or part in {".", ".."} for part in parts):
            raise ContractError("KEY_REF_INVALID", "Benchmark path component is invalid")
        path = self.root.joinpath(*parts)
        if path.resolve() != path or not path.is_relative_to(self.root):
            raise ContractError("KEY_REF_INVALID", "Benchmark file escaped the private root")
        return path

    def directory(self, path: Path) -> None:
        if not path.is_relative_to(self.root) or path.resolve() != path:
            raise ContractError("KEY_REF_INVALID", "Benchmark directory escaped its boundary")
        gateway._ensure_private_tree(path, boundary=self.data_root)

    def read(self, path: Path, maximum: int = 16 * 1024 * 1024) -> bytes:
        if path.resolve() != path or not path.is_relative_to(self.root):
            raise ContractError("KEY_REF_INVALID", "Benchmark file escaped its boundary")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            # Atomic replacement can unlink this already-open, private snapshot.
            # Its fd still denotes consistent bytes; multiple hardlinks remain forbidden.
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink not in {0, 1} or info.st_size > maximum:
                raise ContractError("KEY_REF_INVALID", "Benchmark file is not an owned bounded private regular file")
            data = source.read(maximum + 1)
        if len(data) > maximum:
            raise ContractError("LIMIT_EXCEEDED", "Benchmark file exceeds its size bound")
        return data

    def read_json(self, path: Path, maximum: int = 16 * 1024 * 1024) -> dict:
        value = load_json(self.read(path, maximum))
        if not isinstance(value, dict):
            raise ContractError("INVALID_JSON", "Benchmark JSON must be an object")
        return value

    def lines(self, path: Path, maximum: int, line_limit: int = 8192) -> Iterator[bytes]:
        """Read private JSONL incrementally; neither lines nor files are unbounded."""
        if path.resolve() != path or not path.is_relative_to(self.root):
            raise ContractError("KEY_REF_INVALID", "Benchmark file escaped its boundary")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size > maximum:
                raise ContractError("KEY_REF_INVALID", "JSONL is not an owned bounded private file")
            total = 0
            while line := source.readline(line_limit + 1):
                total += len(line)
                if len(line) > line_limit or total > maximum or not line.endswith(b"\n"):
                    raise ContractError("CONTENT_CONFLICT", "Dataset JSONL is oversized or incomplete")
                yield line

    def write(self, path: Path, content: bytes) -> None:
        if not path.is_relative_to(self.root) or path.resolve() != path or type(content) is not bytes or len(content) > 32 * 1024 * 1024:
            raise ContractError("KEY_REF_INVALID", "Benchmark write is outside its bounds")
        self.directory(path.parent)
        if path.exists():
            self.read(path, 32 * 1024 * 1024)
        temporary = path.with_name(path.name + ".tmp-" + uuid4().hex)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(content)
                target.flush()
                os.fsync(target.fileno())
            temporary.replace(path)
            parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        finally:
            if temporary.exists():
                temporary.unlink()

    def write_json(self, path: Path, value: dict) -> None:
        self.write(path, canonical(value))

    @contextmanager
    def lock(self, name: str = "submission") -> Iterator[None]:
        path = self.path(name + ".lock")
        self.directory(path.parent)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise ContractError("KEY_REF_INVALID", "Benchmark lock is not an owned private file")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def dataset_path(self, dataset_id: str) -> Path:
        return self.path("datasets", uuid_text(dataset_id))

    def group_path(self, group_id: str) -> Path:
        return self.path("groups", uuid_text(group_id))

    def dataset_summary(self, owner: str, dataset_id: str, *, historical: bool = False) -> dict:
        try:
            value = self.read_json(self.dataset_path(dataset_id) / "metadata.json")
        except FileNotFoundError as error:
            raise ContractError("NOT_DECLARED", "Dataset is unavailable to this owner") from error
        if value.get("owner_id") != owner:
            raise ContractError("NOT_DECLARED", "Dataset is unavailable to this owner")
        if value.get("deleted_at") and not historical:
            raise ContractError("DATASET_DELETED", "Dataset has been removed from new experiments")
        return value

    def create_dataset(
        self,
        owner: str,
        *,
        items: Sequence[bytes] | None = None,
        name: str = "",
        dataset_id: str | None = None,
        seed: int | None = None,
        application_metadata: dict | None = None,
        workload_profile_id: str | None = None,
    ) -> dict:
        if type(owner) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", owner):
            raise ContractError("UNAUTHORIZED", "Authenticated dataset owner is required")
        if type(name) is not str or len(name) > 64:
            raise ContractError("LIMIT_EXCEEDED", "Dataset name exceeds 64 characters")
        if items is None:
            if workload_profile_id is not None:
                raise ContractError("SCHEMA_INVALID", "Fixed workloads require encoded synthetic business data")
            seed, payloads = dataset.generate(seed)
            source, generator_version = "auto", dataset.GENERATOR_VERSION
        else:
            payloads = dataset.validate_items(items, workload_profile_id)
            seed, source, generator_version = None, "encoded", "encoded-1"
        identity = str(uuid4()) if dataset_id is None else uuid_text(dataset_id)
        root = self.dataset_path(identity)
        checksum = dataset.content_digest(payloads, workload_profile_id)
        metadata = {
            "dataset_id": identity,
            "owner_id": owner,
            "display_name": name.strip() or "测试数据",
            "source": source,
            "generator_version": generator_version,
            "seed": seed,
            "item_count": len(payloads),
            "raw_bytes": sum(map(len, payloads)),
            "dataset_digest": checksum,
            "created_at": now(),
            "deleted_at": None,
        }
        if workload_profile_id is not None:
            from .workloads import get_profile

            metadata.update(workload_profile_id=workload_profile_id, profile_version=get_profile(workload_profile_id).profile_version)
        if (root / "metadata.json").exists():
            existing = self.dataset_summary(owner, identity)
            if existing["dataset_digest"] != checksum:
                raise ContractError("CONTENT_CONFLICT", "Dataset ID already has different immutable content")
            return existing
        rows = [{"item_index": index, "payload_b64": base64.b64encode(raw).decode("ascii"), "payload_digest": hashlib.sha256(raw).hexdigest()} for index, raw in enumerate(payloads, 1)]
        self.write(root / "items.jsonl", b"".join(canonical(row) + b"\n" for row in rows))
        if application_metadata is not None:
            if len(canonical(application_metadata)) > 1024 * 1024:
                raise ContractError("LIMIT_EXCEEDED", "Application display metadata is too large")
            self.write_json(root / "application.json", application_metadata)
        self.write_json(root / "metadata.json", metadata)
        return metadata

    def dataset_items(self, owner: str, dataset_id: str, *, historical: bool = False) -> tuple[bytes, ...]:
        metadata = self.dataset_summary(owner, dataset_id, historical=historical)
        rows = self.lines(self.dataset_path(dataset_id) / "items.jsonl", 16 * 1024 * 1024)
        payloads = []
        for index, line in enumerate(rows, 1):
            row = load_json(line)
            if index > 2000:
                raise ContractError("CONTENT_CONFLICT", "Stored dataset exceeds 2000 rows")
            if not isinstance(row, dict) or set(row) != {"item_index", "payload_b64", "payload_digest"} or row["item_index"] != index:
                raise ContractError("CONTENT_CONFLICT", "Stored dataset identity changed")
            raw = dataset.decode_item(row["payload_b64"])
            if hashlib.sha256(raw).hexdigest() != row["payload_digest"]:
                raise ContractError("CONTENT_CONFLICT", "Stored dataset content changed")
            payloads.append(raw)
        if len(payloads) != metadata["item_count"] or dataset.content_digest(payloads, metadata.get("workload_profile_id")) != metadata["dataset_digest"]:
            raise ContractError("CONTENT_CONFLICT", "Stored dataset digest changed")
        return tuple(payloads)

    def list_datasets(self, owner: str, page: int = 1, q: str = "") -> dict:
        if type(page) is not int or page < 1 or len(q) > 64:
            raise ContractError("LIMIT_EXCEEDED", "Invalid dataset page or query")
        rows = []
        parent = self.path("datasets")
        if parent.exists():
            for entry in parent.iterdir():
                try:
                    row = self.dataset_summary(owner, entry.name)
                except ContractError as error:
                    if error.code in {"NOT_DECLARED", "DATASET_DELETED"}:
                        continue
                    raise
                if q.casefold() in row["display_name"].casefold():
                    rows.append(row)
        rows.sort(key=lambda row: (row["created_at"], row["dataset_id"]), reverse=True)
        return {"items": rows[(page - 1) * 20 : page * 20], "page": page, "page_size": 20, "total": len(rows)}

    def group_config(self, owner: str, group_id: str) -> dict:
        try:
            value = self.read_json(self.group_path(group_id) / "config.json")
        except FileNotFoundError as error:
            raise ContractError("EXPERIMENT_NOT_FOUND", "Experiment is unavailable to this owner") from error
        if value.get("owner_id") != owner:
            raise ContractError("EXPERIMENT_NOT_FOUND", "Experiment is unavailable to this owner")
        return value

    def delete_dataset(self, owner: str, dataset_id: str) -> dict:
        with self.lock():
            metadata = self.dataset_summary(owner, dataset_id, historical=True)
            active_path = self.path("active.json")
            if active_path.exists():
                active = self.read_json(active_path)
                group = self.read_json(self.group_path(active["group_id"]) / "config.json")
                status = self.read_json(self.group_path(active["group_id"]) / "status.json")
                if group["dataset"]["dataset_id"] == dataset_id and status["status"] not in TERMINAL:
                    raise ContractError("DATASET_IN_USE", "An active experiment references this dataset")
            if metadata["deleted_at"] is None:
                metadata["deleted_at"] = now()
                self.write_json(self.dataset_path(dataset_id) / "metadata.json", metadata)
            return {"dataset_id": dataset_id, "deleted_at": metadata["deleted_at"]}

    def append_sample(self, group_id: str, sample: dict) -> None:
        with self.lock("samples-" + uuid_text(group_id)):
            self._append_sample(group_id, sample)

    def _append_sample(self, group_id: str, sample: dict) -> None:
        path = self.group_path(group_id) / "samples.jsonl"
        self.directory(path.parent)
        if path.exists():
            self.read(path, 32 * 1024 * 1024)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "ab") as target:
            info = os.fstat(target.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise ContractError("KEY_REF_INVALID", "Samples file is not private")
            target.write(canonical(sample) + b"\n")
            target.flush()
            os.fsync(target.fileno())

    def samples(self, group_id: str) -> list[dict]:
        with self.lock("samples-" + uuid_text(group_id)):
            path = self.group_path(group_id) / "samples.jsonl"
            if not path.exists():
                return []
            raw = self.read(path, 32 * 1024 * 1024)
            # A crash can leave a final uncommitted row. Never report it as measured.
            return [load_json(line) for line in raw.split(b"\n")[:-1]]

    def previous_submission(self, owner: str, client_request_id: str, draft: Draft) -> dict | None:
        path = self.path("submissions", owner, uuid_text(client_request_id) + ".json")
        with self.lock():
            return self._previous_submission(path, self.request_fingerprint(owner, draft))

    def request_fingerprint(self, owner: str, draft: Draft) -> str:
        if draft.spec_version != "bench-4":
            return digest(draft.to_dict())
        from .workloads import get_profile

        assert draft.dataset_id is not None
        assert draft.workload_profile_id is not None
        metadata = self.dataset_summary(owner, draft.dataset_id, historical=True)
        return digest({"draft": draft.to_dict(), "dataset_digest": metadata["dataset_digest"], "workload_profile": get_profile(draft.workload_profile_id).snapshot()})

    def _previous_submission(self, index_path: Path, fingerprint: str) -> dict | None:
        if not index_path.exists():
            return None
        previous = self.read_json(index_path)
        if previous["fingerprint"] != fingerprint:
            raise ContractError("IDEMPOTENCY_CONFLICT", "Request ID already has different experiment content")
        status_path = self.group_path(previous["group_id"]) / "status.json"
        if not status_path.exists():
            return None
        status = self.read_json(status_path)["status"]
        active_path = self.path("active.json")
        if status not in TERMINAL:
            if active_path.exists():
                active = self.read_json(active_path)
                if active["group_id"] != previous["group_id"] and self.read_json(self.group_path(active["group_id"]) / "status.json")["status"] not in TERMINAL:
                    raise ContractError("EXPERIMENT_BUSY", "Another formal experiment is active")
            self.write_json(active_path, {"group_id": previous["group_id"]})
        return {"group_id": previous["group_id"], "status": status}

    def submit(self, owner: str, client_request_id: str, draft: Draft, cases: list[dict], environment: dict) -> dict:
        """Store declared cases quickly; the worker resolves pending runtime capabilities."""
        uuid_text(client_request_id)
        request_fingerprint = self.request_fingerprint(owner, draft)
        index_path = self.path("submissions", owner, client_request_id + ".json")
        with self.lock():
            accepted = self._previous_submission(index_path, request_fingerprint)
            if accepted is not None:
                return accepted
            admission = self.path("admission.json")
            if admission.exists() and self.read_json(admission).get("accepting") is not True:
                raise ContractError("EXPERIMENT_BUSY", "Benchmark service is stopping")
            expected_count = (len(draft.signatures) if draft.spec_version == "bench-1" else 1) * len(draft.key_establishment_ids) * len(draft.tls_authentication_ids) * len(draft.network_profile_ids)
            if not cases or len(cases) != expected_count:
                raise ContractError("CONTENT_CONFLICT", "Resolved cases do not match the exact draft product")
            previous = self.read_json(index_path) if index_path.exists() else None
            if previous and previous["fingerprint"] != request_fingerprint:
                raise ContractError("IDEMPOTENCY_CONFLICT", "Request ID already has different experiment content")
            if previous:
                status_path = self.group_path(previous["group_id"]) / "status.json"
                if status_path.exists():
                    return {"group_id": previous["group_id"], "status": self.read_json(status_path)["status"]}
            active_path = self.path("active.json")
            if active_path.exists():
                active = self.read_json(active_path)
                status = self.read_json(self.group_path(active["group_id"]) / "status.json")
                if status["status"] not in TERMINAL:
                    raise ContractError("EXPERIMENT_BUSY", "Only one formal experiment may be active")
            if previous is None:
                previous = {
                    "fingerprint": request_fingerprint,
                    "group_id": str(uuid4()),
                    "dataset_id": draft.dataset_id or str(uuid4()),
                    "dataset_seed": int.from_bytes(os.urandom(4), "big") if draft.dataset_source == "auto" else None,
                    "created_at": now(),
                }
                self.write_json(index_path, previous)
            if draft.dataset_source == "auto":
                metadata = self.create_dataset(owner, dataset_id=previous["dataset_id"], seed=previous["dataset_seed"])
            else:
                metadata = self.dataset_summary(owner, previous["dataset_id"])
                self.dataset_items(owner, previous["dataset_id"])
            if draft.spec_version == "bench-4" and metadata.get("workload_profile_id") != draft.workload_profile_id:
                raise ContractError("CONTENT_CONFLICT", "Historical or different-scene data cannot execute as a fixed workload")
            if draft.spec_version != "bench-4" and metadata.get("workload_profile_id") is not None:
                raise ContractError("CONTENT_CONFLICT", "Versioned fixed data requires bench-4")
            identities = [{**case, "case_id": str(uuid4()), "ordinal": ordinal} for ordinal, case in enumerate(cases, 1)]
            group_id = previous["group_id"]
            config = {
                "group_id": group_id,
                "owner_id": owner,
                "created_at": previous["created_at"],
                "draft": draft.to_dict(),
                "dataset": metadata,
                "cases": identities,
                "planned_repeats": len(identities) * draft.repetitions,
                "planned_messages": len(identities) * draft.repetitions * 100,
                "environment": environment,
                "method": draft.method,
            }
            if draft.spec_version == "bench-4":
                from .workloads import workload_plan

                config.update(workload_plan(draft.workload_profile_id, draft.repetitions, len(identities)))
            root = self.group_path(group_id)
            self.write_json(root / "config.json", config)
            self.write_json(
                root / "status.json",
                {
                    "group_id": group_id,
                    "status": "queued",
                    "cancel_requested": False,
                    "current": None,
                    "started_repeats": 0,
                    "progress": {"phase": "queued", "percent": 0, "completed_repeats": 0, "total_repeats": len(identities) * draft.repetitions},
                    "error": None,
                    "updated_at": now(),
                },
            )
            self.write_json(active_path, {"group_id": group_id})
            return {"group_id": group_id, "status": "queued"}

    def request_cancel(self, owner: str, group_id: str) -> dict:
        self.group_config(owner, group_id)
        with self.lock("state"):
            path = self.group_path(group_id) / "status.json"
            status = self.read_json(path)
            if status["status"] not in TERMINAL:
                status.update(cancel_requested=True, updated_at=now())
                self.write_json(path, status)
            return status

    def update_status(self, group_id: str, **updates: object) -> dict:
        with self.lock("state"):
            path = self.group_path(group_id) / "status.json"
            value = self.read_json(path)
            value.update(updates, updated_at=now())
            self.write_json(path, value)
            return value
