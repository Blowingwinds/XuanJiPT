"""Digest-checked artifact exchange through Docker archive APIs."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from io import BytesIO
from pathlib import PurePosixPath
import re
import tarfile
from typing import BinaryIO, Iterable, Protocol


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class DockerArtifactTransport(Protocol):
    def resolve_container_path(self, container_id: str, path: str) -> str:
        ...

    def ensure_container_directory(self, container_id: str, path: str) -> None:
        ...

    def put_archive(self, container_id: str, path: str, data: bytes) -> bool:
        ...

    def get_archive(self, container_id: str, path: str):
        ...


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    flow_id: str
    path: str
    sha256: str
    byte_count: int
    media_type: str = "application/octet-stream"


@dataclass(frozen=True, slots=True)
class ArtifactPayload:
    reference: ArtifactRef
    data: bytes


class DockerArtifactExchange:
    def __init__(
        self,
        transport: DockerArtifactTransport,
        *,
        max_artifact_bytes: int,
        file_uid: int = 0,
        file_gid: int = 0,
    ) -> None:
        self.transport = transport
        self.max_artifact_bytes = int(max_artifact_bytes)
        if self.max_artifact_bytes <= 0:
            raise ValueError("max_artifact_bytes must be positive")
        self.file_uid = int(file_uid)
        self.file_gid = int(file_gid)
        if self.file_uid < 0 or self.file_gid < 0:
            raise ValueError("artifact file ownership must be non-negative")

    def put(
        self,
        *,
        flow_id: str,
        container_id: str,
        path: str,
        stream: bytes | bytearray | memoryview | BinaryIO | Iterable[bytes],
        expected_sha256: str | None = None,
        media_type: str = "application/octet-stream",
    ) -> ArtifactRef:
        normalized = normalize_work_path(path)
        payload = _read_bounded(stream, self.max_artifact_bytes)
        digest = hashlib.sha256(payload).hexdigest()
        _verify_expected_digest(digest, expected_sha256)
        resolved = self.transport.resolve_container_path(container_id, normalized)
        _require_resolved_work_path(resolved)
        target = PurePosixPath(resolved)
        parent = str(target.parent)
        self.transport.ensure_container_directory(container_id, parent)
        archive = _single_file_archive(
            target.name,
            payload,
            uid=self.file_uid,
            gid=self.file_gid,
        )
        if self.transport.put_archive(container_id, parent, archive) is not True:
            raise RuntimeError("Docker artifact upload was not accepted")
        return ArtifactRef(
            flow_id=str(flow_id),
            path=normalized,
            sha256=digest,
            byte_count=len(payload),
            media_type=str(media_type),
        )

    def get(
        self,
        *,
        flow_id: str,
        container_id: str,
        path: str,
        expected_sha256: str | None = None,
        media_type: str = "application/octet-stream",
    ) -> ArtifactPayload:
        normalized = normalize_work_path(path)
        resolved = self.transport.resolve_container_path(container_id, normalized)
        _require_resolved_work_path(resolved)
        chunks, _ = self.transport.get_archive(container_id, resolved)
        archive_bytes = _join_archive(
            chunks,
            self.max_artifact_bytes + 2 * 1024 * 1024,
        )
        payload = _read_single_regular_file(
            archive_bytes,
            expected_name=PurePosixPath(resolved).name,
            max_bytes=self.max_artifact_bytes,
        )
        digest = hashlib.sha256(payload).hexdigest()
        _verify_expected_digest(digest, expected_sha256)
        reference = ArtifactRef(
            flow_id=str(flow_id),
            path=normalized,
            sha256=digest,
            byte_count=len(payload),
            media_type=str(media_type),
        )
        return ArtifactPayload(reference=reference, data=payload)


def normalize_work_path(path: str) -> str:
    value = str(path)
    if not value or "\x00" in value:
        raise ValueError("artifact path must be below /work")
    candidate = PurePosixPath(value)
    if (
        not candidate.is_absolute()
        or len(candidate.parts) < 3
        or candidate.parts[1] != "work"
        or ".." in candidate.parts
        or str(candidate) != value
    ):
        raise ValueError("artifact path must be normalized below /work")
    return str(candidate)


def _require_resolved_work_path(path: str) -> None:
    candidate = PurePosixPath(str(path))
    if (
        not candidate.is_absolute()
        or len(candidate.parts) < 3
        or candidate.parts[1] != "work"
        or ".." in candidate.parts
    ):
        raise ValueError("artifact path resolves through a symlink outside /work")


def _read_bounded(stream, limit: int) -> bytes:
    if isinstance(stream, (bytes, bytearray, memoryview)):
        payload = bytes(stream)
        if len(payload) > limit:
            raise ValueError("artifact size exceeds configured limit")
        return payload
    chunks: list[bytes] = []
    total = 0
    iterator = _stream_chunks(stream)
    for chunk in iterator:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise TypeError("artifact stream must produce bytes")
        value = bytes(chunk)
        total += len(value)
        if total > limit:
            raise ValueError("artifact size exceeds configured limit")
        chunks.append(value)
    return b"".join(chunks)


def _stream_chunks(stream):
    if hasattr(stream, "read"):
        while True:
            chunk = stream.read(65536)
            if not chunk:
                return
            yield chunk
    else:
        yield from stream


def _single_file_archive(
    name: str,
    payload: bytes,
    *,
    uid: int,
    gid: int,
) -> bytes:
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        info = tarfile.TarInfo(name=name)
        info.size = len(payload)
        info.mode = 0o600
        info.uid = int(uid)
        info.gid = int(gid)
        info.mtime = 0
        archive.addfile(info, BytesIO(payload))
    return output.getvalue()


def _join_archive(chunks: Iterable[bytes], limit: int) -> bytes:
    values: list[bytes] = []
    total = 0
    for chunk in chunks:
        value = bytes(chunk)
        total += len(value)
        if total > limit:
            raise ValueError("Docker artifact archive exceeds configured limit")
        values.append(value)
    return b"".join(values)


def _read_single_regular_file(
    archive_bytes: bytes,
    *,
    expected_name: str,
    max_bytes: int,
) -> bytes:
    with tarfile.open(fileobj=BytesIO(archive_bytes), mode="r:*") as archive:
        members = archive.getmembers()
        if len(members) != 1:
            raise ValueError("Docker artifact archive must contain exactly one file")
        member = members[0]
        if member.name != expected_name or not member.isfile() or member.issym() or member.islnk():
            raise ValueError("Docker artifact archive contains an unsafe member")
        if int(member.size) > max_bytes:
            raise ValueError("artifact size exceeds configured limit")
        source = archive.extractfile(member)
        if source is None:
            raise ValueError("Docker artifact archive file is unreadable")
        payload = source.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise ValueError("artifact size exceeds configured limit")
        return payload


def _verify_expected_digest(actual: str, expected: str | None) -> None:
    if expected is None:
        return
    normalized = str(expected).casefold()
    if _SHA256.fullmatch(normalized) is None or normalized != actual:
        raise ValueError("artifact digest mismatch")
