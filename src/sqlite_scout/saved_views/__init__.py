"""兼容旧导入路径，表格命名视图由 :mod:`saved_table_views` 管理。"""

from ..saved_table_views import SavedTableViewsStore, SavedViewsStore, default_saved_views_path

__all__ = ["SavedTableViewsStore", "SavedViewsStore", "default_saved_views_path"]
