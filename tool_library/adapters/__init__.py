"""Controlled Atomic Action adapter exports."""

from .command_recipe import CommandRecipeAdapter
from .browser import BrowserFetchAdapter
from .file_ops import ApprovedFileWriteAdapter, ScopedFileReadAdapter
from .local_read import FileTypeCommandAdapter, StringsCommandAdapter
from .memory import GraphitiSearchAdapter, MemoryToolAdapter
from .recon import NmapCommandAdapter
from .recon_families import OpenSslTlsProbeAdapter
from .search import SearchProviderAdapter, build_search_adapters
from .static_analysis_families import ObjdumpCommandAdapter, ReadelfCommandAdapter
from tool_library.atomic_adapter import AtomicAdapterRegistry


def build_controlled_adapter_registry() -> AtomicAdapterRegistry:
    return AtomicAdapterRegistry(
        (
            FileTypeCommandAdapter(),
            NmapCommandAdapter(),
            ObjdumpCommandAdapter(),
            OpenSslTlsProbeAdapter(),
            ReadelfCommandAdapter(),
            StringsCommandAdapter(),
        )
    )

__all__ = [
    "ApprovedFileWriteAdapter",
    "BrowserFetchAdapter",
    "CommandRecipeAdapter",
    "FileTypeCommandAdapter",
    "GraphitiSearchAdapter",
    "MemoryToolAdapter",
    "NmapCommandAdapter",
    "ObjdumpCommandAdapter",
    "OpenSslTlsProbeAdapter",
    "ReadelfCommandAdapter",
    "ScopedFileReadAdapter",
    "SearchProviderAdapter",
    "StringsCommandAdapter",
    "build_controlled_adapter_registry",
    "build_search_adapters",
]
