"""YAML loading that never builds Python objects and refuses duplicate keys (PyYAML keeps the last one silently)."""
import yaml


class DuplicateKeyError(ValueError):
    pass


class _Loader(yaml.SafeLoader):
    pass


def _mapping(loader: _Loader, node: yaml.MappingNode, deep: bool = False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=True)
        try:
            dup = key in seen
        except TypeError:
            raise yaml.YAMLError(f"unhashable key {key!r}") from None
        if dup:
            raise DuplicateKeyError(f"duplicate key {key!r}")
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load(text: str):
    """Parse one YAML document. Raises yaml.YAMLError or DuplicateKeyError."""
    return yaml.load(text, Loader=_Loader)  # noqa: S506 - the loader is a SafeLoader subclass
