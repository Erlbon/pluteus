"""What a mix may hold, and the random pick behind Random mix. Shuffle and Random mix on the web pages and the random calls of music apps
(subsonic.py) share these rules:

- a folder with a no-shuffle marker file is left out, with everything below it. It stays listed and playable by hand and by Play all;
- so is a folder with the kids marker, except for a user marked as a child. A child's mix never holds an adult folder;
- `.m4b` audiobooks and songs shorter than the user's minimum are left out.

There is no index: a pick goes down from the top of a library, one random folder at a time, so it is approximate. A song in a small folder
comes up more often than one in a big folder.
"""
from __future__ import annotations

import dataclasses
import os
import random
import time

from . import kinds
from .fs import NotFound, PathError
from .opds import writable

NO_SHUFFLE_MARKERS = (".noshuffle", "noshuffle", "noshuffle.txt")      # an empty file with one of these names
SONGS = 50                       # in one Random mix
SHORTEST = 45                    # seconds: sound effects are shorter
MAX_SHORTEST = 600
MAX_LISTINGS = 300               # folders one pick opens at most
MAX_SECONDS = 6.0                # and how long it looks: on a slow drive the mix is shorter
MAX_DEPTH = 12


def shortest(prefs: dict) -> int:
    """The user's "shortest song in a mix" in seconds; 0 = songs of any length."""
    return prefs.get("mix_shortest", SHORTEST)


def listener(user):
    """The user a mix is made for: a child gets no adult folders, also when the child has the adult right."""
    return dataclasses.replace(user, adult=False) if user.child else user


def left_out(lib, user, root: str, parts) -> bool:
    """The folder itself carries a marker that keeps it, and everything below it, out of this user's mixes."""
    try:
        folder = lib.folder_path(user, root, parts)
    except (NotFound, PathError, OSError):
        return False                                        # it cannot be listed either
    names = NO_SHUFFLE_MARKERS if user.child else (*NO_SHUFFLE_MARKERS, lib.cfg.kids_marker)
    return any(os.path.isfile(os.path.join(folder, name)) for name in names)


def songs_of(lib, meta, entries: list, seconds: int, wanted=("audio",)) -> list:
    """The files among `entries` (of one folder) that may be in a mix, with their sizes and dates. A song whose length cannot be read stays in,
    and so does every video."""
    found = lib.with_stats([e for e in entries if not e.is_dir and kinds.kind_of(e.name) in wanted and not e.name.lower().endswith(".m4b")
                            and writable(e.name)])
    if not seconds:
        return found
    songs = [e for e in found if kinds.kind_of(e.name) == "audio"]
    short = {e.name for e, tags in zip(songs, meta.song_tags_many(songs)) if 0 < tags.get("duration", 0) < seconds}
    return [e for e in found if e.name not in short]


def pick(lib, meta, user, roots: list, count: int, seconds: int, wanted=("audio",)) -> list:
    """Up to `count` files as [(library, entry)], in random order, from the libraries named in `roots`."""
    user, until = listener(user), time.monotonic() + MAX_SECONDS
    listings: dict = {}                                     # (library, parts) -> (its files, its folders) that can still be drawn
    share = max(1, count // 25)                             # files taken from a folder at a time: a long mix opens no more folders than a short one
    tries, hits = dict.fromkeys(roots, 1), dict.fromkeys(roots, 1)

    def listing(root: str, parts: tuple) -> tuple:
        if (root, parts) not in listings:
            entries = []
            if len(parts) <= MAX_DEPTH and not left_out(lib, user, root, parts):
                try:
                    entries = lib.list_dir(user, root, parts, True, False)
                except (NotFound, PathError, OSError):
                    pass
            files = [e for e in entries if not e.is_dir and kinds.kind_of(e.name) in wanted]
            random.shuffle(files)
            listings[root, parts] = files, [e.parts for e in entries if e.is_dir and writable(e.name)]
        return listings[root, parts]

    def draw(root: str) -> list:
        """Some files of one random folder. A folder with nothing left is taken out of the draw, and so is a library."""
        above, here = None, ()
        while True:
            files, folders = listing(root, here)
            if not files and not folders:
                if above is None:
                    del tries[root]
                else:
                    above.remove(here)
                return []
            n = random.randrange(len(folders) + bool(files))       # the files right here are one choice, as each folder is
            if n == len(folders):
                taken = files[-share:]
                del files[-share:]
                return songs_of(lib, meta, taken, seconds, wanted)
            above, here = folders, folders[n]

    found: list = []
    while tries and len(found) < count and len(listings) < MAX_LISTINGS and time.monotonic() < until:
        names = list(tries)                                 # a library where nothing turns up (books) is tried less and less
        root = random.choices(names, [hits[r] / tries[r] for r in names])[0]
        tries[root] += 1
        got = draw(root)
        if got:
            hits[root] += 1
        found += [(root, e) for e in got]
    random.shuffle(found)
    return found[:count]
