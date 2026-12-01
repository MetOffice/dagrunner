# (C) Crown Copyright, Met Office. All rights reserved.
#
# This file is part of 'dagrunner' and is released under the BSD 3-Clause license.
# See LICENSE in the root of the repository for full licensing details.
import os
import pickle
import tempfile
import warnings
from pathlib import Path

from ..config import CONFIG


class _PickleCache:
    def __init__(self, node_id, verbose=False):
        self._node_id = str(node_id).replace(os.sep, "_")
        self._verbose = verbose
        cache_dir = CONFIG["dagrunner_cache"].get("cache_dir", None)
        if cache_dir is None:
            self._pickle_filepath = Path(tempfile.gettempdir()) / "dagrunner_cache"
        else:
            self._pickle_filepath = Path(
                os.path.expanduser(os.path.expandvars(str(cache_dir)))
            )
        self._pickle_filepath = self._pickle_filepath / f"{node_id}.pickle"
        warnings.warn(
            "This class is experimental and untested.  "
            "It may be removed in a future release.",
            DeprecationWarning,
        )

    @property
    def cache_available(self):
        return self._pickle_filepath and os.path.exists(self._pickle_filepath)

    @property
    def cache_filepath(self):
        return self._pickle_filepath

    def load(self):
        if self._pickle_filepath and os.path.exists(self._pickle_filepath):
            if self._verbose:
                print(f"loading pickle for {self._node_id}")
            with open(self._pickle_filepath, "rb") as f:
                return pickle.load(f)

    def dump(self, res):
        if not self._pickle_filepath:
            return
        self._pickle_filepath.parent.mkdir(parents=True, exist_ok=True)
        if self._verbose:
            print(f"saving to pickle: {self._pickle_filepath}")
        try:
            # Atomically create and write (fails if file exists)
            # avoids race condition potential with separate exists check and write
            fd = os.open(self._pickle_filepath, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(fd, "wb") as f:
                pickle.dump(res, f)
        except FileExistsError:
            print(f"pickle file already exists for {self._node_id}, skipping dump")
