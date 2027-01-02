"""Azure Blob Storage: store, fetch and delete uploaded documents."""

import mimetypes
import uuid
from typing import BinaryIO

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import ContentSettings
from azure.storage.blob.aio import BlobServiceClient, StorageStreamDownloader

from app.config import Settings

_OP_TIMEOUT = 60  # seconds
# A piece of a file is held in memory whole. Each download to a slow browser keeps several of them,
# so they are small: with 4 MB pieces 40 stalled downloads took almost 1 GB.
_DOWNLOAD_PIECE_BYTES = 256 * 1024
_PIECES = {
    "max_single_put_size": 4 * 1024 * 1024,
    "max_single_get_size": _DOWNLOAD_PIECE_BYTES,
    "max_chunk_get_size": _DOWNLOAD_PIECE_BYTES,
}
_ensured: set[str] = set()  # containers this process has already created or found


def blob_name_for(document_id: uuid.UUID, filename: str = "") -> str:
    """Deterministic blob name from the document id, preserving the original extension."""
    ext = ""
    if filename:
        parts = filename.rsplit(".", 1)
        if len(parts) == 2:
            ext = f".{parts[1].lower()}"
    return f"{document_id}{ext or '.bin'}"


def make_blob_service_client(settings: Settings) -> BlobServiceClient:
    if settings.azure_storage_connection_string:
        return BlobServiceClient.from_connection_string(
            settings.azure_storage_connection_string, **_PIECES
        )

    from app.azure_credential import get_azure_credential

    return BlobServiceClient(
        settings.azure_storage_account_url,
        credential=get_azure_credential(),
        **_PIECES,
    )


async def ensure_container(client: BlobServiceClient, container: str) -> None:
    if container in _ensured:
        return
    try:
        await client.create_container(container, timeout=_OP_TIMEOUT)
    except ResourceExistsError:
        pass
    _ensured.add(container)


async def upload_file(
    client: BlobServiceClient, container: str, blob_name: str, data: BinaryIO, length: int
) -> None:
    """Upload an open file of `length` bytes. Overwrites if the name already exists."""
    await ensure_container(client, container)
    content_type = mimetypes.guess_type(blob_name)[0] or "application/octet-stream"
    blob = client.get_blob_client(container=container, blob=blob_name)
    await blob.upload_blob(
        data,
        length=length,
        overwrite=True,
        content_settings=ContentSettings(content_type=content_type),
        timeout=_OP_TIMEOUT,
    )


async def open_file(
    client: BlobServiceClient, container: str, blob_name: str
) -> StorageStreamDownloader[bytes]:
    """Start a download: `size` is known at once, `chunks()` fetches the file piece by piece.

    Raises ResourceNotFoundError if there is no such file.
    """
    blob = client.get_blob_client(container=container, blob=blob_name)
    return await blob.download_blob(timeout=_OP_TIMEOUT)


async def download_file(client: BlobServiceClient, container: str, blob_name: str) -> bytes:
    stream = await open_file(client, container, blob_name)
    return await stream.readall()


async def delete_file(client: BlobServiceClient, container: str, blob_name: str) -> None:
    blob = client.get_blob_client(container=container, blob=blob_name)
    try:
        await blob.delete_blob(timeout=_OP_TIMEOUT)
    except ResourceNotFoundError:
        pass  # already gone
