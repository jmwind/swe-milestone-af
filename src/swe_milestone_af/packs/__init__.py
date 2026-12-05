"""Task pack registry for SWE-Milestone-AF."""
from __future__ import annotations

from typing import Any

from .navidrome_web import NavidromeLibraryWebPack
from .navidrome_web_m8 import NavidromeLibraryWebM8Pack
from .ripgrep_glob import RipgrepGlobPack
from .ripgrep_glob_m8 import RipgrepGlobM8Pack
from .room_list_micro import RoomListMicroPack
from .room_list_web import RoomListWebPack
from .truss_sort import TrussSortPack


def get_pack(pack_id: str) -> Any:
    packs = {
        "room-list-micro": RoomListMicroPack(),
        "room-list-web": RoomListWebPack(),
        "truss-sort": TrussSortPack(),
        "ripgrep-glob": RipgrepGlobPack(),
        "ripgrep-glob-m8": RipgrepGlobM8Pack(),
        "navidrome-library-web": NavidromeLibraryWebPack(),
        "navidrome-library-web-m8": NavidromeLibraryWebM8Pack(),
    }
    if pack_id not in packs:
        raise KeyError(f"Unknown task pack: {pack_id}. Available: {', '.join(sorted(packs))}")
    return packs[pack_id]


def list_packs() -> list[dict[str, Any]]:
    return [
        get_pack(pid).summary()
        for pid in (
            "room-list-micro",
            "room-list-web",
            "truss-sort",
            "ripgrep-glob",
            "ripgrep-glob-m8",
            "navidrome-library-web",
            "navidrome-library-web-m8",
        )
    ]
