# (C) Crown Copyright, Met Office. All rights reserved.
#
# This file is part of 'dagrunner' and is released under the BSD 3-Clause license.
# See LICENSE in the root of the repository for full licensing details.
import os
from unittest import mock

import pytest

from dagrunner.config import GlobalConfiguration
from dagrunner.runner import _handle_clobber
from dagrunner.utils._cache import _PickleCache


@pytest.fixture
def mock_config(tmp_path):
    DummyConfig = GlobalConfiguration._INI_PARAMETERS.copy()
    DummyConfig.update(
        {"dagrunner_cache": {"enabled": True, "cache_dir": str(tmp_path)}}
    )
    patch_config1 = mock.patch("dagrunner.execute_graph.CONFIG", new=DummyConfig)
    patch_config2 = mock.patch("dagrunner.utils._cache.CONFIG", new=DummyConfig)

    with patch_config1 as p1, patch_config2 as p2:
        yield (p1, p2)


def test_starting_node_order(tmp_path, mock_config):
    graph = {
        "node1": (None, None, [], {"node_id": "node1"}),
        "node2": (None, None, ["node1"], {"node_id": "node2"}),
        "node3": (None, None, ["node2"], {"node_id": "node3"}),
    }

    # write node1 cache
    node1_cache = _PickleCache("node1")
    node1_cache.cache_filepath.write_text("dummy data")
    _handle_clobber(graph, verbose=True)

    # node1 should have been clobbered while node2 and node3 remain
    assert "node1" not in graph
    assert "node2" in graph
    assert "node3" in graph


@pytest.mark.parametrize(
    "check_timestamp, expected_remaining",
    [
        # timestamps ignored: existing outputs are skipped regardless of age
        (False, {"node3"}),
        # node2's input (node1) is newer than node2's output, so node2 must rerun
        (True, {"node2", "node3"}),
    ],
)
def test_check_timestamp(mock_config, check_timestamp, expected_remaining):
    graph = {
        "node1": (None, None, [], {"node_id": "node1"}),
        "node2": (None, None, ["node1"], {"node_id": "node2"}),
        "node3": (None, None, ["node2"], {"node_id": "node3"}),
    }
    for node_id, mtime in {"node1": 200, "node2": 100}.items():
        path = _PickleCache(node_id).cache_filepath
        path.write_text("dummy data")
        os.utime(path, (mtime, mtime))

    _handle_clobber(graph, check_timestamp=check_timestamp)

    assert set(graph) == expected_remaining
