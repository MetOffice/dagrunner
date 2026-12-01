# (C) Crown Copyright, Met Office. All rights reserved.
#
# This file is part of 'dagrunner' and is released under the BSD 3-Clause license.
# See LICENSE in the root of the repository for full licensing details.
import os
from unittest import mock

import pytest
from dask.tokenize import tokenize
from dask.utils import apply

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


def _chain_graph(edges):
    """Build a graph as ExecuteGraph does: tokenised keys, node ids in properties."""
    nodes = {node for edge in edges for node in edge}
    return {
        tokenize(node): (
            apply,
            None,
            [tokenize(src) for src, dst in edges if dst == node],
            {"node_id": node},
        )
        for node in nodes
    }


def _remaining(graph):
    return {task[3]["node_id"] for task in graph.values()}


def _write_outputs(mtimes):
    for node_id, mtime in mtimes.items():
        path = _PickleCache(node_id).cache_filepath
        path.write_text("dummy data")
        os.utime(path, (mtime, mtime))


def test_forward_order_keeps_ancestors_required_elsewhere(mock_config):
    # a -> b -> c
    # a -> d
    # 'a', 'b' and 'c' are cached but 'd' is not, so 'a' is still needed by 'd'.
    graph = _chain_graph([("a", "b"), ("b", "c"), ("a", "d")])

    cached_nodes = ["a", "b", "c"]
    _write_outputs({node: 1 for node in cached_nodes})
    _handle_clobber(graph, verbose=True)

    # "a" is kept because "d" must run and depends on it
    # "b" and "c" are cached and nothing that needs to run depends on them
    assert _remaining(graph) == {"a", "d"}


def test_reverse_order_keeps_ancestors_required_elsewhere(mock_config):
    # a -> b -> c
    # a -> d
    # 'c' is cached but 'd' is not, so 'a' is still needed by 'd'.
    graph = _chain_graph([("a", "b"), ("b", "c"), ("a", "d")])
    _write_outputs({"c": 1})

    _handle_clobber(graph, reverse_order=True)

    # "a" is kept because it is an ancestor of "d" which is not cached
    # "b" and "c" are cached/redundant and nothing that needs to run depends on them
    assert _remaining(graph) == {"a", "d"}


@pytest.mark.parametrize(
    "check_timestamp, expected_remaining",
    [
        # timestamps ignored: node2 is reused (kept for node3), node1 is not needed
        (False, {"node2", "node3"}),
        # node2's input (node1) is newer than node2's output, so node2 must rerun
        # and its input node1 is kept
        (True, {"node1", "node2", "node3"}),
    ],
)
def test_check_timestamp(mock_config, check_timestamp, expected_remaining):
    graph = _chain_graph([("node1", "node2"), ("node2", "node3")])
    _write_outputs({"node1": 200, "node2": 100})

    _handle_clobber(graph, check_timestamp=check_timestamp)

    assert _remaining(graph) == expected_remaining


@pytest.mark.parametrize(
    "check_timestamp, mtimes, expected_remaining",
    [
        # nothing cached, everything must run
        (False, {}, {"a", "b", "c", "d"}),
        # first cached node from the termination end is kept, ancestors removed
        (False, {"c": 1}, {"c", "d"}),
        (False, {"b": 1, "c": 1}, {"c", "d"}),
        # cached termination node needs nothing to run
        (False, {"d": 1}, set()),
        # an uncached node upstream of the cached node doesn't matter
        (False, {"b": 1}, {"b", "c", "d"}),
        # timestamps ignored unless requested (input 'b' newer than output 'c')
        (False, {"b": 9, "c": 1}, {"c", "d"}),
        # stale 'c' is not reusable, so the walk continues to the cached 'b'
        (True, {"b": 9, "c": 1}, {"b", "c", "d"}),
        # fresh outputs are reused when checking timestamps
        (True, {"b": 1, "c": 9}, {"c", "d"}),
    ],
)
def test_reverse_order(mock_config, check_timestamp, mtimes, expected_remaining):
    # a -> b -> c -> d
    graph = _chain_graph([("a", "b"), ("b", "c"), ("c", "d")])
    _write_outputs(mtimes)

    _handle_clobber(graph, check_timestamp=check_timestamp, reverse_order=True)

    assert _remaining(graph) == expected_remaining
