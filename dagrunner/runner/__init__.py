# (C) Crown Copyright, Met Office. All rights reserved.
#
# This file is part of 'dagrunner' and is released under the BSD 3-Clause license.
# See LICENSE in the root of the repository for full licensing details.
import os

from dask.core import get_deps

from dagrunner.utils._cache import _PickleCache


def _handle_clobber(
    dask_graph, check_timestamp=False, reverse_order=False, verbose=False
):
    """
    Skip commands (nodes) in the graph.

    A node is skipped (removed) when it does not need to run and no node that does
    need to run depends on its output.  A cached node which a running node depends
    on is kept so that its output can be loaded.

    Args:
    - `dask_graph`: The Dask graph representing the tasks and their dependencies.
      Nodes are removed from this graph in place.
    - `check_timestamp`: If True, an existing output is only reused when none of its
      inputs' outputs are newer.  If False, the existence of the output is sufficient.
    - `reverse_order`: If True, walk from the termination nodes back towards the
      starting nodes, stopping at the first node in each branch whose own output is
      reusable; its ancestors are not required.  If False, walk from the starting
      nodes, where a node must also run if any of its predecessors must run.
    - `verbose`: Boolean flag indicating whether to print verbose output.

    This function is described by the following pseudo-code::

        for branch in graph:
          # Iterate over nodes in our branch from the starting node to
          # termination node.  Iterate from termination to starting node if
          # reverse_order is True.
          for node in branch:
            if ((output of this node (command) already exists) AND
                   (check_timestamp is False OR
                    input sources have modified timestamp older than output)):
                node does not need to run
            else:
                node needs to run
                Mark all node successor dependencies as 'needs to run'
                (reverse_order: its predecessors are examined instead)

        Remove those nodes which neither need to run nor are depended upon by a node
        that does.

    """

    def get_node_id(node):
        # return node id from the tokenised node name
        return dask_graph[node][3]["node_id"]

    def get_node_args_id(node):
        # return node positional args from the tokenised node name
        return [get_node_id(arg) for arg in dask_graph[node][2]]

    def output_reusable(node):
        # Target exists (and inputs are older when checking timestamps).
        node_path = _PickleCache(get_node_id(node)).cache_filepath
        if not os.path.isfile(node_path):
            return False
        if check_timestamp:
            out_modtime = os.path.getmtime(node_path)
            for arg in get_node_args_id(node):
                arg_path = _PickleCache(arg).cache_filepath
                if (
                    os.path.isfile(arg_path)
                    and os.path.getmtime(arg_path) > out_modtime
                ):
                    return False
        return True

    pred_deps, succ_deps = get_deps(dask_graph)
    required = set()

    if reverse_order:

        def mark_required(node):
            if node in required:
                return
            required.add(node)
            if not output_reusable(node):
                for pred_node in pred_deps[node]:
                    mark_required(pred_node)

        for node, successors in succ_deps.items():
            if not successors and not output_reusable(node):
                mark_required(node)
    else:
        needs_run = {}

        def node_needs_run(node):
            if node not in needs_run:
                needs_run[node] = not output_reusable(node) or any(
                    [node_needs_run(pred_node) for pred_node in pred_deps[node]]
                )
            return needs_run[node]

        def mark_required(node):
            if node in required:
                return
            required.add(node)
            if node_needs_run(node):
                for pred_node in pred_deps[node]:
                    mark_required(pred_node)

        for node in dask_graph:
            if node_needs_run(node):
                mark_required(node)

    for node in [node for node in dask_graph if node not in required]:
        if verbose:
            print(f"skipping existing file: {node} ({get_node_id(node)})")
        dask_graph.pop(node)
