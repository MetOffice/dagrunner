# (C) Crown Copyright, Met Office. All rights reserved.
#
# This file is part of 'dagrunner' and is released under the BSD 3-Clause license.
# See LICENSE in the root of the repository for full licensing details.
import dataclasses
import operator
from typing import Hashable, Iterable, Union

import networkx as nx

from . import as_iterable, subset_equality, visualisation


def _update_node_ancestry(
    graph: nx.DiGraph,
    filter_nodes: set[Hashable],
    filtered_nodes: set[Hashable] = None,
    ancestors: bool = True,
    descendants: bool = False,
    exclude: bool = False,
) -> set[Hashable]:
    """
    Helper function to easily filter networkx graphs.

    Args:
    - `graph`: The graph to filter.
    - `filter_nodes`: The nodes to filter.
    - `filtered_nodes`: The nodes to filter from.
    - `ancestors`: Whether to include ancestors.
    - `descendants`: Whether to include descendants.
    - `exclude`: Whether to exclude the nodes (inclusion otherwise).
    """
    if filtered_nodes is None:
        filtered_nodes = set([])
    op = operator.ior if not exclude else operator.isub
    filtered_nodes = op(filtered_nodes, filter_nodes)  # +/- filtered nodes
    if descendants or ancestors:
        for node in filter_nodes:
            if descendants:
                filtered_nodes = op(
                    filtered_nodes, set(nx.descendants(graph, node))
                )  # +/- descendants of node
            if ancestors:
                filtered_nodes = op(
                    filtered_nodes, set(nx.ancestors(graph, node))
                )  # +/- ancestors of node
    return filtered_nodes


def get_subset_with_dependencies(
    graph: nx.DiGraph, filter_list: Union[dict, Iterable[dict]]
) -> nx.DiGraph:
    """
    Helper function to easily filter networkx graphs.

    Each item in our filter list determines whether its node should be included or
    excluded.

    Args:
    - `graph`: The graph to filter.
    - `filter_list`: The list of filters to apply.
        Each item in this list should take the form:
            {node: <node>, exclude: <bool>, descendants: <bool>, ancestors: <bool>}
    """
    filter_list = as_iterable(filter_list)
    include_subset = [
        pattern for pattern in filter_list if not pattern.get("exclude", False)
    ]
    exclude_subset = [
        pattern for pattern in filter_list if pattern.get("exclude", False)
    ]

    # include filter
    ##################
    if include_subset:
        dependencies = set([])
        for pattern in include_subset:
            node_pattern = pattern["node"]
            filtered_nodes = set(
                filter(lambda node: subset_equality(node_pattern, node), graph.nodes)
            )
            _update_node_ancestry(
                graph,
                filtered_nodes,
                dependencies,
                exclude=False,
                descendants=pattern.get("descendants", False),
                ancestors=pattern.get("ancestors", True),
            )
    else:
        # include all nodes
        dependencies = set(graph.nodes)

    # exclude filter
    ##################
    for pattern in exclude_subset:
        node_pattern = pattern["node"]
        filtered_nodes = set(
            filter(lambda node: subset_equality(node_pattern, node), dependencies)
        )
        _update_node_ancestry(
            graph,
            filtered_nodes,
            dependencies,
            exclude=True,
            descendants=pattern.get("descendants", False),
            ancestors=pattern.get("ancestors", False),
        )
    return graph.subgraph(dependencies)


def partition_graph_by_target(
    graph: nx.DiGraph,
    decouple_properties: Union[str, Iterable[str]] = None,
) -> tuple[
    dict[Hashable, nx.DiGraph],
    dict[
        Hashable,
        Union[dict[Hashable, tuple[Hashable, ...]], None],
    ],
]:
    """
    Partition a DAG by matching targets and property-based dependency boundaries.

    Args:
    - `graph`: A directed acyclic graph. Nodes must expose the named properties.
    - `decouple_properties`: One or more node properties. An edge crossing a change
      in any of these properties is a boundary. With no properties, each partition
      contains all ancestors of its target.

    Returns:
        Two dictionaries keyed by target node: ancestor subgraph copies and a
        decoupled-node lookup. Each subgraph contains all ancestors of its target,
        including the segments upstream of property-based boundaries. The lookup maps
        each target to None or to a dictionary of supplier targets mapped to their
        decoupled (upstream boundary) nodes, i.e. those that must complete first.
        Each supplier maps to a tuple of boundary nodes. Both dictionaries are in
        graph iteration order.
        Graph, node and edge attributes are preserved with NetworkX shallow-copy
        semantics; the input graph is not modified.

    Raises:
        ValueError: If the graph is not directed and acyclic, an upstream boundary
            node has no supplying target, or the resulting subgraph dependencies
            are cyclic.
        TypeError: If the graph has parallel edges.
        AttributeError: If a node does not expose a decoupling property.
    """
    if not nx.is_directed_acyclic_graph(graph):
        raise ValueError("Target partitioning requires a directed acyclic graph.")
    if graph.is_multigraph():
        raise TypeError("Target partitioning does not support parallel edges.")

    properties = tuple(as_iterable(decouple_properties))
    property_values = {
        node: tuple(getattr(node, name) for name in properties) for node in graph
    }

    targets = [node for node, degree in graph.out_degree if degree == 0]

    def _is_boundary_edge(source_props, dest_props):
        """Check if edge is a boundary, treating None values as transparent."""
        for src_val, dst_val in zip(source_props, dest_props):
            # If either value is None, it's transparent to decoupling
            if src_val is None or dst_val is None:
                continue
            # Different non-None values create a boundary
            if src_val != dst_val:
                return True
        return False

    boundary_edges = [
        (source, destination)
        for source, destination in graph.edges
        if _is_boundary_edge(property_values[source], property_values[destination])
    ]
    decoupled = graph.copy()
    decoupled.remove_edges_from(boundary_edges)
    partition_nodes = {
        target: nx.ancestors(graph, target) | {target} for target in targets
    }
    supplier_nodes = {
        target: nx.ancestors(decoupled, target) | {target} for target in targets
    }
    owners = {}
    for target, nodes in supplier_nodes.items():
        for node in nodes:
            owners.setdefault(node, []).append(target)

    subgraphs = {}
    decoupled_nodes = {}
    execution_order = nx.DiGraph()
    execution_order.add_nodes_from(targets)
    for target, nodes in partition_nodes.items():
        subgraph = graph.subgraph(nodes).copy()
        boundary_nodes_by_supplier = {}
        for source, destination in boundary_edges:
            if destination not in nodes:
                continue
            suppliers = owners.get(source)
            if not suppliers:
                raise ValueError(f"Boundary node {source!r} has no supplying target.")
            external = [supplier for supplier in suppliers if supplier != target]
            for supplier in external:
                boundary_nodes_by_supplier.setdefault(supplier, {}).setdefault(
                    source, None
                )
        subgraphs[target] = subgraph
        decoupled_nodes[target] = {
            supplier: tuple(node_map)
            for supplier, node_map in boundary_nodes_by_supplier.items()
        } or None
        execution_order.add_edges_from(
            (supplier, target) for supplier in boundary_nodes_by_supplier
        )
    if not nx.is_directed_acyclic_graph(execution_order):
        raise ValueError("Subgraph dependencies are cyclic.")
    return subgraphs, decoupled_nodes


def collapse_graph(
    graph: nx.DiGraph,
    collapse_properties: Union[str, Iterable[str]],
    collapsed_data_summary: bool = False,
):
    """
    Collapses a directed graph by grouping nodes based on specified properties.

    This function modifies the input graph by collapsing nodes that share the same
    values for the specified properties. It also generates mappings to track the
    relationship between the collapsed nodes and the original nodes.

    Args:
    - `graph`: The directed graph to be collapsed. The nodes of the graph
        must be dataclass instances.
    - `collapse_properties`: A single property or an iterable
        of properties to collapse the graph along. These properties must exist in the
        dataclass definition of the graph nodes.
    - `collapsed_data_summary`
        Where False, the collapsed node data lookup returned is a set of all
        contributing node data dictionaries (excluding any collapse properties).
        If True, this set of dictionaries is merged into a single dictionary of value
        sets.  Useful for representing large amounts of data in a more compact form,
        at the cost of loosing associative relationship between data keys and values.


    Returns:
        Tuple[nx.DiGraph, Dict[Any, Set[str]], Dict[Any, Dict[str, List[Any]]]]:
            - The collapsed graph as a new `nx.DiGraph` object.
            - A dictionary, mapping each collapsed node to a set representing the data
              across the uncollapsed node set.  See 'collapsed_data_summary' where this
              may change.
            - A dictionary mapping each collapsed node to a dictionary of the
              collapsed properties and their corresponding sorted values from
              the original nodes.

    Raises:
        TypeError: If the nodes of the graph are not dataclass instances.

    Notes:
    - The function uses `dataclasses.replace` to create new nodes with updated
        properties for collapsing.
    - The `subset_equality` function is used to determine if a node in the original
        graph matches a collapsed node.

    """
    node_data_lookup = {}
    node_collapsed_lookup = {}
    collapse_properties = as_iterable(collapse_properties)
    if not dataclasses.is_dataclass(next(iter(graph.nodes))):
        raise TypeError(
            "Graph collapse along properties only supported for dataclasses right now."
        )

    # collapsed graph generation
    collapse_properties = {property: None for property in collapse_properties}
    collapsed_graph = nx.relabel_nodes(
        graph,
        {
            node: dataclasses.replace(node, **collapse_properties)
            for node in graph.nodes
        },
    )

    # create lookup between collapsed node and the associated data and
    # properties of uncollated nodes.
    for node in collapsed_graph.nodes:
        filtered_nodes = set(
            filter(lambda gnode: subset_equality(node, gnode), graph.nodes)
        )
        node_collapsed_lookup[node] = {
            property: set([getattr(node, property) for node in filtered_nodes])
            for property in collapse_properties
        }
        for key in node_collapsed_lookup[node]:
            try:
                node_collapsed_lookup[node][key] = sorted(
                    node_collapsed_lookup[node][key],
                    key=lambda x: (x is None, x),
                )
            except TypeError:
                continue

        if collapsed_data_summary:
            merged = {}
            node_data_lookup[node] = merged
            for gnode in filtered_nodes:
                for k, v in graph.nodes(data=True)[gnode].items():
                    if k in collapse_properties:
                        continue
                    if v:
                        if isinstance(v, Iterable) and not isinstance(v, (str, bytes)):
                            try:
                                merged.setdefault(k, set()).update(v)
                            except TypeError:
                                merged.setdefault(k, set()).add(str(v))
                        else:
                            merged.setdefault(k, set()).add(v)
        else:
            node_data_lookup[node] = set(
                [
                    str(
                        {
                            key: val
                            for key, val in graph.nodes(data=True)[gnode].items()
                            if key not in collapse_properties
                        }
                    )
                    for gnode in filtered_nodes
                ]
            )
        collapsed_graph.nodes[
            node
        ].clear()  # remove node data as this is now stored in the lookup

    graph = collapsed_graph
    return graph, node_data_lookup, node_collapsed_lookup


def visualise_graph(
    graph: nx.DiGraph,
    backend: str = "mermaid",
    collapse_properties: Union[str, Iterable[str]] = None,
    title: str = None,
    output_filepath: str = None,
    **kwargs,
):
    """
    Visualise a networkx graph.

    Plots each disconnected branch of nodes with their connected edges of its own
    distinct color.  Intended for plotting small graphs, whether filtered (e.g. a graph
    filtered for a specific leadtime or diagnostic) and or collapsed along specified
    dimensions (e.g. collapsing along the 'leadtime' property).
    This function serves as a wrapper to select the appropriate visualisation backend
    and handle node collapsing before rendering the graph.

    Args:
    - `graph`: The graph to visualise.
    - `backend`: The backend to use for visualisation.  Supported values include
      'mermaid' (javascript, default) and 'matplotlib' (experimental and unsupported).
      See [visualise_graph_mermaid](#function-visualise_graph_mermaid).
    - `collapse_properties`: One or more properties to collapse nodes on.  Only
      supported for nodes represented by dataclasses right now.
    - `title`: The title of the visualisation.
    - `output_filepath`: The output filepath to save the visualisation to.
      Note that the output format may affect how the visualisation is rendered, with
      ".html" being the recommended format for full visualisation features.  Please
      read the documentation for the visualisation backend for more details on
      supported formats and their implications for visualisation.
    - `**kwargs`: Additional keyword arguments to pass to the visualisation backend.
      The default and only supported backend right now (mermaid) supports the following
      keyword arguments:
      - `group_by`: One or more property to group nodes by (i.e. subgraphing)
      - `label_by`: One or more property to label visualisation nodes by.
    """
    node_data_lookup = node_collapsed_lookup = None
    if collapse_properties:
        graph, node_data_lookup, node_collapsed_lookup = collapse_graph(
            graph, collapse_properties
        )

    if backend == "mermaid":
        visualisation.visualise_graph_mermaid(
            graph,
            title=title,
            output_filepath=output_filepath,
            node_data_lookup=node_data_lookup,
            node_tooltip_lookup=node_collapsed_lookup,
            **kwargs,
        )
    elif backend == "matplotlib":
        node_info_lookup = None
        if collapse_properties:
            node_info_lookup = {
                key: {**node_data_lookup[key], **node_collapsed_lookup[key]}
                for key in node_data_lookup
            }
        visualisation.visualise_graph_matplotlib(
            graph,
            title=title,
            output_filepath=output_filepath,
            node_info_lookup=node_info_lookup,
            **kwargs,
        )
    else:
        raise ValueError(f"Unsupported visualisation backend: {backend}")
