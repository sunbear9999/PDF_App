"""Small read-only Qt table model used by the stock views."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt


class ReadOnlyTable(QAbstractTableModel):
    def __init__(self, headers, parent):
        super().__init__(parent)
        self.headers = headers
        self.values = ()

    def replace(self, values):
        self.beginResetModel()
        self.values = tuple(values)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.values)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.values[index.row()][index.column()]
        return None
