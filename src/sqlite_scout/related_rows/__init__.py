"""兼容旧导入路径；新功能位于 :mod:`sqlite_scout.related_records`。"""

from ..related_records import (
    ForeignKey,
    _canonical_column_names,
    _config_path,
    _connection_database_path,
    _count_mapping_matches,
    _count_related,
    _foreign_keys,
    _identifier,
    _primary_key,
    _record,
    _relationship,
    _relationships,
    _require_table,
    _rowid_alias,
    _table_names,
    list_manual_relations,
    record_key_fields,
    record_payload,
    related_payload,
    save_manual_relation,
)

__all__ = [
    "ForeignKey",
    "list_manual_relations",
    "record_key_fields",
    "record_payload",
    "related_payload",
    "save_manual_relation",
]
