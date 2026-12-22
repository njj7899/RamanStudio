"""Keep numerical row indices separate from tree positions and expansion state."""
from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem


class SampleItem(QTreeWidgetItem):
    def __init__(self, icon, text):
        super().__init__([text])
        from uuid import uuid4
        self.uid=uuid4().hex
        self.setIcon(icon)

    def setIcon(self, icon):
        super().setIcon(0, icon)

    def setToolTip(self, tip):
        super().setToolTip(0, tip)

    def text(self, column=0):
        return super().text(column)

    def setText(self, text):
        super().setText(0, text)

    def checkState(self, column=0):
        return super().checkState(column)

    def setCheckState(self, state):
        super().setCheckState(0, state)


class SampleTree(QTreeWidget):
    currentRowChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.rows = []
        self.setHeaderHidden(True)
        self.setExpandsOnDoubleClick(False)
        self.setIndentation(17)
        self.setUniformRowHeights(True)
        self.setTextElideMode(Qt.ElideRight)
        self.itemCollapsed.connect(self.focus_visible_ancestor)
        self.currentItemChanged.connect(
            lambda item, previous: self.currentRowChanged.emit(self.row(item)))

    def keyPressEvent(self,e):
        if e.key()==Qt.Key_Delete and hasattr(self,"delete_rows"):
            self.delete_rows()
            return
        super().keyPressEvent(e)

    def focus_visible_ancestor(self, *_):
        selected = self.currentItem()
        if selected is None:
            return
        ancestor = selected.parent()
        while ancestor is not None:
            if not ancestor.isExpanded():
                selected = ancestor
            ancestor = ancestor.parent()
        if selected is not self.currentItem():
            self.setCurrentItem(selected)

    def clear(self):
        self.rows.clear()
        super().clear()

    def addItem(self, item, parent=None):
        item.index_number = len(self.rows)
        self.rows.append(item)
        if parent is None:
            self.addTopLevelItem(item)
        else:
            node = self.rows[parent]
            node.addChild(item)
            node.setExpanded(True)

    def item(self, index):
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def row(self, item):
        return item.index_number if item is not None else -1

    def currentRow(self):
        return self.row(self.currentItem())

    def setCurrentRow(self, index):
        item = self.item(index)
        self.setCurrentItem(item)
        if item is not None:
            self.scrollToItem(item)

    def collapsed(self):
        return [i for i,item in enumerate(self.rows) if item.childCount() and not item.isExpanded()]

    def rebuild_after_removal(self, index, parents):
        closed = self.collapsed()
        old = self.rows
        for node in old:
            node.takeChildren()
        self.invisibleRootItem().takeChildren()
        self.rows = []
        for i,node in enumerate(old):
            if i != index:
                self.addItem(node, parents.get(len(self.rows)))
        for i in closed:
            if i != index:
                old[i].setExpanded(False)


def remaining_parents(parents, index):
    """Splice out one node. Promote the earliest child if a root is removed."""
    children = sorted(i for i,p in parents.items() if p == index)
    successor = parents.get(index, children[0] if children else None)
    def remap(i):
        return i - int(i > index)
    result = {}
    for child, parent in parents.items():
        if child == index:
            continue
        if parent == index:
            parent = successor
        if parent != child:
            result[remap(child)] = remap(parent)
    return result
